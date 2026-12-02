"""Run short, self-cleaning PostgreSQL concurrency and isolation demos.

    python manage.py dbms_demo deadlock
    python manage.py dbms_demo isolation

Both demos open independent database sessions. The deadlock example uses
transaction-scoped advisory locks; the isolation example creates a uniquely
named temporary-purpose table and drops it when finished.
"""
import concurrent.futures
import secrets
import threading
import uuid

from django.core.management.base import BaseCommand, CommandError
from django.db import connection


class Command(BaseCommand):
    help = "Demonstrate PostgreSQL deadlock prevention and transaction isolation."

    def add_arguments(self, parser):
        parser.add_argument("demo", choices=("deadlock", "isolation"))

    def handle(self, *args, **options):
        if connection.vendor != "postgresql":
            raise CommandError("These demonstrations require PostgreSQL.")
        if options["demo"] == "deadlock":
            self.deadlock_demo()
        else:
            self.isolation_demo()

    @staticmethod
    def connect():
        conn = connection.Database.connect(**connection.get_connection_params())
        conn.autocommit = False
        return conn

    def deadlock_demo(self):
        """Create a real lock cycle, observe PostgreSQL abort one tx, then order locks."""
        lock_a = secrets.randbits(62) + 1
        lock_b = lock_a + 1
        first = self.connect()
        second = self.connect()
        barrier = threading.Barrier(2)
        try:
            with first.cursor() as cur:
                cur.execute("SELECT pg_advisory_xact_lock(%s)", [lock_a])
            with second.cursor() as cur:
                cur.execute("SELECT pg_advisory_xact_lock(%s)", [lock_b])

            def request_second_lock(conn, key):
                try:
                    barrier.wait(timeout=5)
                    with conn.cursor() as cur:
                        cur.execute("SELECT pg_advisory_xact_lock(%s)", [key])
                    conn.commit()
                    return "completed"
                except Exception as exc:
                    conn.rollback()
                    if getattr(exc, "pgcode", None) == "40P01":  # deadlock_detected
                        return "deadlock detected; PostgreSQL aborted this transaction"
                    raise

            self.stdout.write("Two transactions hold one lock each and request the other's lock...")
            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                futures = [pool.submit(request_second_lock, first, lock_b),
                           pool.submit(request_second_lock, second, lock_a)]
                try:
                    outcomes = [future.result(timeout=15) for future in futures]
                except Exception as exc:
                    first.rollback()
                    second.rollback()
                    raise CommandError(f"Deadlock demonstration did not finish cleanly: {exc}") from exc
            self.stdout.write("Observed: " + " | ".join(outcomes))
            if not any("deadlock detected" in outcome for outcome in outcomes):
                raise CommandError("Expected PostgreSQL to detect the lock cycle, but it did not.")
        finally:
            first.rollback()
            second.rollback()
            first.close()
            second.close()

        self.stdout.write("Now both sessions acquire locks in the same sorted order...")
        first, second = self.connect(), self.connect()
        barrier = threading.Barrier(2)

        def acquire_in_order(conn):
            try:
                barrier.wait(timeout=5)
                with conn.cursor() as cur:
                    for key in sorted((lock_a, lock_b)):
                        cur.execute("SELECT pg_advisory_xact_lock(%s)", [key])
                conn.commit()
                return "completed without deadlock"
            except Exception:
                conn.rollback()
                raise

        try:
            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                outcomes = [future.result(timeout=15) for future in
                            (pool.submit(acquire_in_order, first), pool.submit(acquire_in_order, second))]
            self.stdout.write("Observed: " + " | ".join(outcomes))
            self.stdout.write(self.style.SUCCESS("Demo complete. Advisory locks were transaction-scoped; no application rows changed."))
        except Exception as exc:
            raise CommandError(f"Ordered-lock demonstration did not finish cleanly: {exc}") from exc
        finally:
            first.rollback()
            second.rollback()
            first.close()
            second.close()

    def isolation_demo(self):
        """Contrast READ COMMITTED and REPEATABLE READ using two sessions."""
        table = "dbms_demo_" + uuid.uuid4().hex
        quoted = f"{connection.ops.quote_name('public')}.{connection.ops.quote_name(table)}"
        setup = self.connect()
        reader = writer = None
        try:
            with setup.cursor() as cur:
                cur.execute(f"CREATE TABLE {quoted} (id integer PRIMARY KEY, value integer NOT NULL)")
                cur.execute(f"INSERT INTO {quoted} (id, value) VALUES (1, 10)")
            setup.commit()

            reader, writer = self.connect(), self.connect()
            reader.set_session(isolation_level="READ COMMITTED")
            with reader.cursor() as cur:
                cur.execute(f"SELECT value FROM {quoted} WHERE id = 1")
                before = cur.fetchone()[0]
            with writer.cursor() as cur:
                cur.execute(f"UPDATE {quoted} SET value = 20 WHERE id = 1")
            writer.commit()
            with reader.cursor() as cur:
                cur.execute(f"SELECT value FROM {quoted} WHERE id = 1")
                after = cur.fetchone()[0]
            reader.commit()
            self.stdout.write(f"READ COMMITTED: same transaction read {before}, then {after} after another transaction committed.")

            with setup.cursor() as cur:
                cur.execute(f"UPDATE {quoted} SET value = 10 WHERE id = 1")
            setup.commit()
            reader.set_session(isolation_level="REPEATABLE READ")
            with reader.cursor() as cur:
                cur.execute(f"SELECT value FROM {quoted} WHERE id = 1")
                before = cur.fetchone()[0]
            with writer.cursor() as cur:
                cur.execute(f"UPDATE {quoted} SET value = 20 WHERE id = 1")
            writer.commit()
            with reader.cursor() as cur:
                cur.execute(f"SELECT value FROM {quoted} WHERE id = 1")
                after = cur.fetchone()[0]
            reader.commit()
            self.stdout.write(f"REPEATABLE READ: same transaction read {before}, then {after} despite another commit.")
            if before != after:
                raise CommandError("Expected REPEATABLE READ to retain its transaction snapshot.")
            self.stdout.write(self.style.SUCCESS("Demo complete. The uniquely named demo table will now be removed."))
        finally:
            if reader is not None:
                reader.rollback()
                reader.close()
            if writer is not None:
                writer.rollback()
                writer.close()
            try:
                with setup.cursor() as cur:
                    cur.execute(f"DROP TABLE IF EXISTS {quoted}")
                setup.commit()
            finally:
                setup.close()
