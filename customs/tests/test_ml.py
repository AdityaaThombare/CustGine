"""ML pipeline: artifacts, feature parity, leakage, reproducibility, fallbacks, monitoring."""
import json
import os
import tempfile
from pathlib import Path
from unittest import mock

import joblib
import numpy as np
import pandas as pd
from django.core.management import call_command
from django.test import SimpleTestCase

from customs.management.commands.seed_hscodes import HS_CODE_SEED_DATA
from customs.ml import clearance_predictor, common, features as F, health, hs_suggester, risk_model
from customs.ml.training import dataset as ds, pipeline, risk as risk_train
from customs.ml.training.catalog import HS_CATALOG
from customs.models import HSCode, MLPredictionLog, Shipment
from customs.services import ml_monitoring, workflow
from .factories import BaseTestCase, line


class TrainingPipelineTests(SimpleTestCase):
    """Pure pipeline tests on a small throw-away dataset (no database)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.tmp = tempfile.TemporaryDirectory()
        cls.data = Path(cls.tmp.name) / "d.csv"
        ds.generate_dataset(cls.data, n_shipments=900, seed=7)
        cls.df = ds.load_dataset(cls.data)
        cls.split = ds.assign_splits(cls.df)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()
        super().tearDownClass()

    def test_dataset_is_deterministic(self):
        again = ds.load_dataset(self._regen(7))
        pd.testing.assert_frame_equal(self.df, again)
        self.assertNotEqual(self.df["unit_price"].sum(), ds.load_dataset(self._regen(8))["unit_price"].sum())

    def _regen(self, seed):
        p = Path(self.tmp.name) / f"d{seed}.csv"
        ds.generate_dataset(p, n_shipments=900, seed=seed)
        return p

    def test_split_is_disjoint_stratified_and_deterministic(self):
        sp = ds.assign_splits(self.df)
        self.assertTrue((sp == self.split).all())
        self.assertEqual(set(sp), {"train", "val", "test"})
        sizes = sp.value_counts()
        self.assertEqual(sizes.sum(), len(self.df))
        rates = self.df.groupby(sp)["is_fraud"].mean()
        self.assertLess(rates.max() - rates.min(), 0.03)

    def test_reference_tables_use_train_rows_only(self):
        train = self.df[self.split == "train"]
        tampered = self.df.copy()
        tampered.loc[self.split != "train", "unit_price"] *= 1000      # val/test rows must not matter
        a = F.fit_reference_tables(train)
        b = F.fit_reference_tables(tampered[self.split == "train"])
        self.assertEqual(a, b)

    def test_risk_features_do_not_depend_on_fraud_labels(self):
        ref = F.fit_reference_tables(self.df[self.split == "train"])
        a = risk_train.build_feature_frame(self.df, ref)
        flipped = self.df.assign(is_fraud=~self.df["is_fraud"])
        b = risk_train.build_feature_frame(flipped, ref)
        pd.testing.assert_frame_equal(a, b)          # no target leakage into features
        prior = json.loads((Path(F.__file__).parent / "reference" / "country_risk.json").read_text())
        self.assertIn("NOT learned from any fraud label", prior["_notice"])

    def test_unsupervised_model_never_sees_labels(self):
        train_only_flipped = self.df.copy()
        m = self.split == "train"
        train_only_flipped.loc[m, "is_fraud"] = ~train_only_flipped.loc[m, "is_fraud"]
        b1, _, _ = risk_train.train_and_evaluate(self.df, self.split)
        b2, _, _ = risk_train.train_and_evaluate(train_only_flipped, self.split)
        np.testing.assert_array_equal(b1["score_ref"], b2["score_ref"])        # forest + scaler unaffected by labels
        self.assertEqual(b1["ref_tables"], b2["ref_tables"])
        self.assertEqual(b1["feature_names"], b2["feature_names"])

    def test_training_is_reproducible_and_reports_are_written(self):
        out1, out2 = Path(self.tmp.name) / "o1", Path(self.tmp.name) / "o2"
        r1 = pipeline.run(data_path=self.data, out_dir=out1, log=lambda m: None)
        r2 = pipeline.run(data_path=self.data, out_dir=out2, log=lambda m: None)
        for k in ("hs", "risk", "clearance"):
            a, b = dict(r1[k]), dict(r2[k])
            for volatile in ("trained_at", "version", "artifact_sha256"):
                a.pop(volatile), b.pop(volatile)
            self.assertEqual(a, b, k)
        for k in ("hs", "risk", "clearance"):
            rep = json.loads((out1 / "reports" / f"{k}_report.json").read_text())
            self.assertTrue(rep["dataset"]["synthetic"])
            self.assertEqual(rep["n_train"] + rep["n_val"] + rep["n_test"], 900)
            md = (out1 / "reports" / f"{k}_report.md").read_text(encoding="utf-8")
            self.assertIn("SYNTHETIC DATA", md)
            self.assertIn("Limitations", md)
        manifest = json.loads((out1 / "manifest.json").read_text())
        self.assertEqual(set(manifest["models"]), {"hs", "risk", "clearance"})
        risk_rep = r1["risk"]
        self.assertGreater(risk_rep["isolation_forest"]["roc_auc"], 0.6)        # sanity: better than chance on this data
        self.assertIn("rule_based", risk_rep["baselines"])
        self.assertIn("feature_selection", risk_rep)
        self.assertEqual(set(r1["clearance"]["interval_calibration"]), {"q80", "q90"})
        self.assertTrue(r1["clearance"]["handles_unseen_categories"])

    def test_catalog_codes_exist_in_the_tariff_seed(self):
        seeded = {row[0] for row in HS_CODE_SEED_DATA}
        self.assertEqual({c[0] for c in HS_CATALOG} - seeded, set())

    def test_chronological_splits_respect_time_order(self):
        from customs.ml.training import live_dataset as lds
        sample = pd.DataFrame({
            "shipment_id": range(1, 21),
            "created_at": pd.date_range("2026-01-01", periods=20, freq="D", tz="UTC"),
        })
        sp = lds.assign_chronological_splits(sample)
        self.assertEqual(set(sp), {"train", "val", "test"})
        self.assertTrue((sp.iloc[:12] == "train").all())
        self.assertTrue((sp.iloc[12:16] == "val").all())
        self.assertTrue((sp.iloc[16:] == "test").all())

    def test_immediate_live_input_scoring_works_without_saving_shipment(self):
        from customs.ml.training import live_pipeline
        with mock.patch("customs.models.HSCode.objects.filter") as qs_mock, \
             mock.patch("customs.ml.hs_suggester.suggest_with_meta") as hs_mock:
            qs_mock.return_value.first.return_value = None
            hs_mock.return_value = {
                "suggestions": [{"hs_code": "85076000", "confidence": 0.91}],
                "source": "model", "model_version": "test", "note": "", "latency_ms": 1.0,
            }
            out = live_pipeline.test_live_input({
                "product_description": "lithium ion ev battery pack",
                "declared_value_inr": 160000,
                "quantity": 10,
                "origin_country": "Japan",
                "port_of_entry": "JNPT Nhava Sheva",
                "direction": "IMPORT",
            }, threshold=0.85)
        self.assertEqual(out["input_used"]["hs_code"], "85076000")
        self.assertIn("risk_score", out["risk"])
        self.assertIn("predicted_days", out["clearance_eta"])


class FeatureParityTests(BaseTestCase):
    def test_inference_features_equal_training_features(self):
        """The same shipment, expressed as a training-dataset row, yields identical features."""
        bundle, _ = common.load_bundle("risk")
        s = self.file(lines=[line(hs="85171200", value="900000.00", qty="50", desc="android smartphone")], country="USA")
        live = risk_model.compute_features(s, bundle)
        row = pd.DataFrame([{"hs_code": "85171200", "declared_value_inr": 900000.0, "quantity": 50.0, "is_restricted": False,
                             "origin_country": "USA", "importer_prior_flagged_count": 0}])
        trained = risk_train.build_feature_frame(row.assign(**{}), bundle["ref_tables"]).iloc[0].to_dict()
        for k in F.RISK_FEATURES + F.EXTRA_FEATURES:
            self.assertAlmostEqual(live[k], trained[k], places=9, msg=k)

    def test_value_deviation_uses_unit_price_against_reference(self):
        bundle, _ = common.load_bundle("risk")
        ref, _ = F.reference_unit_price(bundle["ref_tables"], "84713010")
        s = self.file(lines=[line(value=str(ref * 10 * 0.5), qty="10")])
        self.assertAlmostEqual(risk_model.compute_features(s, bundle)["value_deviation_ratio"], 0.5, places=2)

    def test_unknown_origin_and_unseen_hs_code_are_handled(self):
        ref = {"by_hs": {"84713010": 40000.0}, "by_chapter": {}}
        f = F.risk_feature_row([("99999999", 1000, 1, False)], "Narnia", 0, ref)
        self.assertEqual((f["ref_missing"], f["origin_known"], f["value_deviation_ratio"]), (1.0, 0.0, 1.0))
        self.assertTrue(all(np.isfinite(v) for v in f.values()))
        f2 = F.risk_feature_row([("84713010", 1000, 0, False)], "", -5, ref)         # zero quantity, bad history count
        self.assertTrue(all(np.isfinite(v) for v in f2.values()))
        self.assertEqual(f2["importer_prior_flagged_count"], 0.0)

    def test_scoring_rejects_empty_declarations(self):
        s = Shipment.objects.create(importer_exporter=self.importer, direction="IMPORT", carrier_name="c", port_of_entry="p", origin_country="o")
        with self.assertRaises(ValueError):
            risk_model.score_shipment(s)

    def test_underpriced_scores_higher_than_normal(self):
        normal = self.file(lines=[line(value="450000.00", qty="10")])
        cheap = self.file(lines=[line(value="1000.00", qty="10")])
        self.assertGreater(cheap.risk_score, normal.risk_score + 0.3)
        self.assertTrue(cheap.fraud_flag and not normal.fraud_flag)

    def test_score_is_rank_not_probability_and_probability_is_separate(self):
        s = self.file(lines=[line(value="1000.00")])
        r = risk_model.score_shipment(s)
        self.assertFalse(r["is_fallback"])
        self.assertIsNotNone(r["calibrated_probability"])
        self.assertNotEqual(r["calibrated_probability"], r["risk_score"])
        self.assertTrue(any(x["feature"] == "value_deviation_ratio" for x in r["reasons"]))

    def test_threshold_is_configurable_at_runtime(self):
        from customs.services.config import set_setting
        s = self.file(lines=[line(value="500000.00")])
        base = risk_model.score_shipment(s, threshold=0.99)
        self.assertFalse(base["fraud_flag"])
        set_setting("RISK_SCORE_INSPECTION_THRESHOLD", 0.05, self.admin)
        s2 = self.file()
        self.assertTrue(s2.fraud_flag)


class ArtifactAndFallbackTests(BaseTestCase):
    def setUp(self):
        common.clear_cache()
        self.addCleanup(common.clear_cache)

    def test_shipped_artifacts_are_healthy_and_versioned(self):
        res = health.check_all()
        self.assertTrue(all(r["ok"] for r in res), res)
        self.assertTrue(all(r["version"].count("-v2.") == 1 for r in res))
        call_command("ml_check_artifacts", verbosity=0)
        call_command("ml_evaluate", verbosity=0)          # shipped artifacts reproduce the stored report metrics

    def test_missing_artifacts_fall_back_and_say_so(self):
        with tempfile.TemporaryDirectory() as empty, mock.patch.dict(os.environ, {"ML_ARTIFACTS_DIR": empty}):
            common.clear_cache()
            s = self.file(lines=[line(value="1000.00")])           # filing must keep working
            self.assertEqual(s.status, "UNDER_ASSESSMENT")
            r = risk_model.score_shipment(s)
            self.assertTrue(r["is_fallback"])
            self.assertEqual(r["model_version"], "rule_based_fallback_v1")
            self.assertIn("unavailable", r["reasons"][0]["text"])
            eta = clearance_predictor.predict_clearance_days(s, 0.5)
            self.assertTrue(eta["is_fallback"])
            hs = hs_suggester.suggest_with_meta("laptop computer")
            self.assertEqual(hs["source"], "keyword_fallback")
            self.assertTrue(all(x["confidence"] is None for x in hs["suggestions"]))
            self.assertIn("unavailable", hs["note"])
            logs = MLPredictionLog.objects.filter(shipment=s, model_name__in=["RISK_SCORER", "CLEARANCE_ETA"])
            self.assertTrue(logs.exists() and all(l.is_fallback for l in logs))
            self.assertGreaterEqual(ml_monitoring.monitoring_summary()["models"][0]["fallback"] + ml_monitoring.monitoring_summary()["models"][1]["fallback"], 2)
            self.assertFalse(all(r["ok"] for r in health.check_all()))

    def test_incompatible_artifact_is_rejected_not_loaded(self):
        with tempfile.TemporaryDirectory() as d:
            bundle = joblib.load(common.artifact_dir() / common.BUNDLE_FILES["hs"])
            bundle["meta"] = {**bundle["meta"], "sklearn_version": "0.1.0"}
            joblib.dump(bundle, Path(d) / common.BUNDLE_FILES["hs"])
            with mock.patch.dict(os.environ, {"ML_ARTIFACTS_DIR": d}):
                common.clear_cache()
                b, status = common.load_bundle("hs")
                self.assertIsNone(b)
                self.assertIn("retrain", status["reason"])
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / common.BUNDLE_FILES["risk"]).write_bytes(b"corrupt")
            with mock.patch.dict(os.environ, {"ML_ARTIFACTS_DIR": d}):
                common.clear_cache()
                self.assertIsNone(common.load_bundle("risk")[0])

    def test_empty_and_odd_descriptions(self):
        for text in ("", "   ", None):
            self.assertEqual(hs_suggester.suggest_with_meta(text)["suggestions"], [])
        for text in ("zzzzzz qqqq", "!!!", "a" * 5000, "ラップトップ"):
            out = hs_suggester.suggest_with_meta(text)
            self.assertIn(out["source"], ("model", "keyword_fallback"))

    def test_hs_suggestions_are_real_tariff_records(self):
        out = hs_suggester.suggest_with_meta("surgical instrument set", top_k=5)
        self.assertEqual(out["suggestions"][0]["hs_code"], "90183900")
        self.assertTrue(0 < out["suggestions"][0]["confidence"] <= 1)
        codes = [s["hs_code"] for s in out["suggestions"]]
        self.assertEqual(HSCode.objects.filter(pk__in=codes).count(), len(codes))
        # a code the model knows but the tariff table lacks is never offered
        with mock.patch.object(HSCode.objects, "in_bulk", return_value={}):
            out2 = hs_suggester.suggest_with_meta("surgical instrument set")
            self.assertEqual(out2["source"], "keyword_fallback")

    def test_low_confidence_is_flagged(self):
        out = hs_suggester.suggest_with_meta("laptop", min_confidence=0.999999)
        self.assertTrue(out["suggestions"][0]["low_confidence"])
        self.assertIn("not confident", out["note"].lower())

    def test_clearance_interval_and_unseen_port(self):
        s = self.file()
        known = clearance_predictor.predict_clearance_days(s, 0.2)
        self.assertLessEqual(known["low"], known["predicted_days"])
        self.assertLessEqual(known["predicted_days"], known["high"])
        self.assertGreaterEqual(known["low"], 0.5)
        Shipment.objects.filter(pk=s.pk).update(port_of_entry="Port Not In Training Data")
        s.refresh_from_db()
        unseen = clearance_predictor.predict_clearance_days(s, 0.2)
        self.assertGreater(unseen["high"] - unseen["low"], (known["high"] - known["low"]) * 1.2)
        self.assertTrue(any("not seen" in f for f in unseen["factors"]))
        self.assertIn("not a guaranteed", known["note"].lower())


class MonitoringTests(BaseTestCase):
    def test_prediction_logging_and_outcome_backfill(self):
        s = self.to_cleared()
        logs = {l.model_name: l for l in MLPredictionLog.objects.filter(shipment=s)}
        self.assertTrue(all(l.model_version for l in logs.values()))
        self.assertIn("selected_hs_code", logs["HS_SUGGESTER"].actual_outcome)
        self.assertIn("actual_days", logs["CLEARANCE_ETA"].actual_outcome)
        self.assertIsNone(logs["RISK_SCORER"].actual_outcome)               # no inspection happened: no label invented
        out = ml_monitoring.outcome_metrics()
        self.assertEqual(out["clearance"]["labelled"], 1)
        self.assertEqual(out["risk"]["labelled"], 0)
        self.assertIsNone(out["risk"]["precision"])

    def test_inspection_outcome_feeds_risk_metrics(self):
        s = self.file(lines=[line(value="1000.00")])
        self.assess_and_route(s, inspect=True)
        insp = s.inspections.get()
        workflow.assign_inspection(self.officer, insp, self.inspector)
        workflow.record_inspection(self.inspector, insp, "FAIL", "Goods do not match the invoice at all.")
        out = ml_monitoring.outcome_metrics()["risk"]
        self.assertEqual((out["labelled"], out["tp"]), (1, 1))
        self.assertIn("biased", out["caveat"])

    def test_officer_reclassification_is_tracked_against_the_suggestion(self):
        s = self.file()
        d = s.declarations.get()
        workflow.reclassify_declaration(self.officer, d, "85171200", "Actually phones")
        out = ml_monitoring.outcome_metrics()["hs"]
        self.assertEqual(out["officer_corrections"], 1)
        self.assertEqual(out["user_labelled"], 1)
        self.assertEqual(out["officer_labelled"], 1)
        self.assertIsNotNone(out["officer_top1_agreement"])

    def test_summary_reports_missing_predictions_and_drift(self):
        s = Shipment.objects.create(importer_exporter=self.importer, direction="IMPORT", carrier_name="c", port_of_entry="p", origin_country="o")
        from customs.models import Declaration
        Declaration.objects.create(shipment=s, hs_code_id="84713010", product_description="x", declared_value_inr=1, quantity=1)
        s.refresh_from_db()        # signal moved it to UNDER_ASSESSMENT; scoring never ran (on-commit hook not executed)
        summ = ml_monitoring.monitoring_summary()
        self.assertGreaterEqual(summ["unscored_shipments"], 1)
        self.assertFalse(summ["drift"]["available"])                         # too few predictions: stated, not faked

    def test_task_failures_are_recorded_and_visible(self):
        from customs.models import TaskRun
        from customs.tasks import score_shipment_risk_task
        with mock.patch("customs.services.analysis.analyze_shipment", side_effect=RuntimeError("model exploded")):
            with self.assertRaises(RuntimeError):
                score_shipment_risk_task.apply(args=[1], throw=True)
        run = TaskRun.objects.filter(status="FAILURE").first()
        self.assertIn("model exploded", run.error)
        self.assertEqual(ml_monitoring.monitoring_summary()["task_failures"], 1)


class PredictionFreshnessTests(BaseTestCase):
    def test_initial_filing_does_not_duplicate_scoring_dispatch(self):
        with mock.patch("customs.services.workflow.dispatch_after_commit", wraps=workflow.dispatch_after_commit) as spy:
            s = self.file(lines=[
                line(hs="84713010", value="450000.00", qty="10", desc="laptop"),
                line(hs="85171200", value="900000.00", qty="50", desc="android smartphone"),
            ])
        self.assertEqual(s.status, Shipment.Status.UNDER_ASSESSMENT)
        self.assertEqual(spy.call_count, 1)

    def test_declaration_add_edit_delete_and_reclassify_refresh_predictions(self):
        s = self.file(lines=[line(hs="84713010", value="450000.00", qty="10", desc="laptop")])
        self.assertFalse(s.fraud_flag)

        # Adding another declaration line refreshes predictions after commit
        d2 = workflow.add_declaration(
            self.importer, s, hs_code="85171200", product_description="android smartphone",
            declared_value_inr="100.00", quantity="50",
        )
        s.refresh_from_db()
        self.assertTrue(s.fraud_flag)
        self.assertEqual(s.status, Shipment.Status.UNDER_ASSESSMENT)

        # Editing declaration value back to normal refreshes predictions
        workflow.update_declaration(self.importer, d2, declared_value_inr="900000.00")
        s.refresh_from_db()
        self.assertFalse(s.fraud_flag)

        # Officer reclassification refreshes predictions while staying advisory
        old_score = s.risk_score
        workflow.reclassify_declaration(self.officer, d2, "90183900", "Surgical equipment per invoice")
        s.refresh_from_db()
        self.assertIsNotNone(s.risk_score)
        self.assertNotEqual(s.risk_score, old_score)
        self.assertEqual(s.status, Shipment.Status.UNDER_ASSESSMENT)

        # Deleting one declaration re-scores the remaining declaration
        workflow.delete_declaration(self.importer, d2)
        s.refresh_from_db()
        self.assertIsNotNone(s.risk_score)

        # Deleting the last declaration clears stored predictions
        last_decl = s.declarations.get()
        workflow.delete_declaration(self.importer, last_decl)
        s.refresh_from_db()
        self.assertIsNone(s.risk_score)
        self.assertFalse(s.fraud_flag)
        self.assertEqual(s.risk_reasons, [])
        self.assertIsNone(s.predicted_clearance_days)
        self.assertIsNone(s.predicted_clearance_low)
        self.assertIsNone(s.predicted_clearance_high)

    def test_closed_shipments_reject_declaration_changes_and_skip_rescoring(self):
        s = self.to_cleared()
        decl = s.declarations.get()
        orig_score = s.risk_score
        with self.assertRaises(workflow.WorkflowError):
            workflow.add_declaration(self.importer, s, hs_code="85171200", product_description="x",
                                     declared_value_inr="100.00", quantity="1")
        with self.assertRaises(workflow.WorkflowError):
            workflow.update_declaration(self.importer, decl, declared_value_inr="100.00")
        with self.assertRaises(workflow.WorkflowError):
            workflow.delete_declaration(self.importer, decl)
        with self.assertRaises(workflow.WorkflowError):
            workflow.reclassify_declaration(self.officer, decl, "85171200", "Closed test")
        from customs.services.analysis import analyze_shipment
        analyze_shipment(s.pk)
        s.refresh_from_db()
        self.assertEqual(s.risk_score, orig_score)


class LiveRetrainingAndEvaluationTests(BaseTestCase):
    def test_live_retrain_and_live_eval_on_real_db_rows(self):
        from django.test import override_settings
        from customs.ml.training import live_pipeline
        from customs.models import MLTrainingRun

        self.to_cleared()
        s2 = self.file(lines=[line(hs="85076000", value="1000.00", qty="10", desc="lithium ion ev battery pack")])
        self.assess_and_route(s2, inspect=True)
        insp = s2.inspections.get()
        workflow.assign_inspection(self.officer, insp, self.inspector)
        workflow.record_inspection(self.inspector, insp, "FAIL", "Under-invoiced lithium battery cells.")

        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"ML_ARTIFACTS_DIR": d}):
            common.clear_cache()
            res = live_pipeline.retrain_from_live_db(
                models=("hs", "risk", "clearance"), trigger="MANUAL", out_dir=d, force=True,
            )
            self.assertTrue(res["promoted"])
            self.assertGreaterEqual(res["dataset"]["live_rows"], 2)
            self.assertEqual(MLTrainingRun.objects.filter(promoted=True).count(), 1)
            for k in ("hs", "risk", "clearance"):
                self.assertTrue((Path(d) / common.BUNDLE_FILES[k]).exists())

            eval_out = live_pipeline.evaluate_live_data(record=True)
            self.assertGreaterEqual(eval_out["live_rows"], 2)
            self.assertGreater(eval_out["hs_all"]["n"], 0)
            self.assertGreater(eval_out["risk"]["n"], 0)
            self.assertGreater(eval_out["clearance"]["n"], 0)
            self.assertEqual(MLTrainingRun.objects.filter(trigger="LIVE_TEST").count(), 1)

            with override_settings(ML_AUTO_RETRAIN_ON_INPUT=True, ML_RETRAIN_DEBOUNCE_SECONDS=1):
                from django.core.cache import cache
                cache.clear()
                self.file(lines=[line(hs="85414300", value="140000.00", qty="10", desc="solar pv panel 550w")])
                self.assertGreaterEqual(MLTrainingRun.objects.filter(trigger="INPUT").count(), 1)
