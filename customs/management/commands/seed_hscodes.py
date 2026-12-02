"""
Seeds a realistic subset of HS codes based on the actual Indian Customs
Tariff chapter structure (publicly published by CBIC), so demo data isn't
arbitrary. This is a representative subset for prototype purposes, not the
full ~12,000-line tariff schedule.
"""
from decimal import Decimal
from django.core.management.base import BaseCommand
from customs.models import HSCode

# (hs_code, description, chapter, duty_rate_percent, igst_rate_percent, is_restricted)
HS_CODE_SEED_DATA = [
    ("01012100", "Live horses, pure-bred breeding animals", "01", 30.00, 5.00, True),
    ("02071200", "Frozen chicken, not cut in pieces", "02", 30.00, 5.00, True),
    ("03061790", "Frozen shrimps and prawns (other)", "03", 30.00, 5.00, True),
    ("08021200", "Shelled almonds, fresh or dried", "08", 35.00, 12.00, True),
    ("09011111", "Coffee Arabica, not roasted, not decaffeinated", "09", 100.00, 5.00, True),
    ("09023020", "Black tea (fermented), in packings <= 3 kg", "09", 100.00, 5.00, True),
    ("10063000", "Semi-milled or wholly milled rice", "10", 70.00, 5.00, True),
    ("15119020", "Refined bleached deodorised palm olein", "15", 15.00, 5.00, True),
    ("17019900", "Refined sugar", "17", 50.00, 5.00, False),
    ("21069099", "Food preparations not elsewhere specified", "21", 30.00, 18.00, True),
    ("22042190", "Wine of fresh grapes, in containers <= 2 L", "22", 150.00, 28.00, True),
    ("25232910", "Ordinary Portland cement, grey", "25", 0.00, 28.00, False),
    ("27101990", "Lubricating oils and industrial petroleum preparations", "27", 5.00, 18.00, False),
    ("29339990", "Heterocyclic organic chemical compounds (API intermediates)", "29", 7.50, 18.00, True),
    ("30049099", "Medicaments (other), for retail sale", "30", 10.00, 12.00, True),
    ("31021000", "Urea, whether or not in aqueous solution", "31", 5.00, 5.00, True),
    ("33049990", "Beauty, skincare and cosmetic preparations", "33", 20.00, 18.00, True),
    ("38089199", "Insecticides and agricultural pest-control formulations", "38", 10.00, 18.00, True),
    ("39201090", "Plates, sheets, film of polymers of ethylene", "39", 10.00, 18.00, False),
    ("39233090", "Plastic bottles, flasks and rigid packaging containers", "39", 15.00, 18.00, False),
    ("40111000", "New pneumatic tyres, of rubber, for motor cars", "40", 15.00, 28.00, False),
    ("44071100", "Coniferous sawn pine wood timber", "44", 5.00, 18.00, True),
    ("48025590", "Uncoated printing and writing paper rolls/sheets", "48", 10.00, 12.00, False),
    ("52010015", "Raw cotton, staple length 28.5-34.5 mm", "52", 10.00, 5.00, False),
    ("61091000", "T-shirts, singlets, of cotton, knitted", "61", 20.00, 12.00, False),
    ("62034200", "Men's or boys' trousers and denim jeans, of cotton", "62", 20.00, 12.00, False),
    ("63026090", "Cotton terry towels and bath linen", "63", 20.00, 5.00, False),
    ("64039990", "Footwear with rubber/plastic outer soles and leather uppers", "64", 35.00, 18.00, False),
    ("69072100", "Ceramic vitrified floor and wall tiles", "69", 15.00, 18.00, False),
    ("70052990", "Non-wired float glass sheets", "70", 10.00, 18.00, False),
    ("71131910", "Jewellery of gold, unstudded", "71", 15.00, 3.00, True),
    ("72104900", "Flat-rolled iron/steel, plated/coated with zinc", "72", 12.50, 18.00, False),
    ("73041990", "Seamless steel line pipes for oil or gas pipelines", "73", 10.00, 18.00, False),
    ("76061200", "Rectangular aluminium alloy plates, sheets and strips", "76", 7.50, 18.00, False),
    ("84148011", "Air compressors for industrial refrigeration and HVAC", "84", 7.50, 18.00, False),
    ("84151010", "Split-system air conditioning machines", "84", 20.00, 28.00, False),
    ("84212190", "Water filtering and RO purifying machinery", "84", 7.50, 18.00, False),
    ("84433290", "Laser and inkjet computer printers", "84", 0.00, 18.00, False),
    ("84713010", "Personal computers / laptops", "84", 0.00, 18.00, False),
    ("84715000", "Enterprise rack servers and desktop processing units", "84", 0.00, 18.00, False),
    ("84818090", "Industrial taps, cocks and stainless control valves", "84", 7.50, 18.00, False),
    ("85015210", "Three-phase AC electric induction motors (750W-75kW)", "85", 10.00, 18.00, False),
    ("85044090", "Static power converters, inverters and UPS units", "85", 10.00, 18.00, False),
    ("85076000", "Lithium-ion rechargeable battery packs", "85", 15.00, 18.00, True),
    ("85171200", "Smartphones / mobile telephones", "85", 20.00, 18.00, False),
    ("85287200", "Colour television receivers/monitors", "85", 20.00, 18.00, False),
    ("85414300", "Photovoltaic solar cells assembled into modules or panels", "85", 40.00, 12.00, False),
    ("85423100", "Electronic integrated circuits — processors and controllers", "85", 0.00, 18.00, False),
    ("85444290", "Insulated copper electric cables with connectors", "85", 10.00, 18.00, False),
    ("87032291", "Motor cars, petrol engine 1000-1500cc", "87", 60.00, 28.00, False),
    ("87089900", "Motor vehicle spare parts and chassis accessories", "87", 15.00, 28.00, False),
    ("87112019", "Motorcycles with piston engine 50-250cc", "87", 50.00, 28.00, False),
    ("88062200", "Unmanned aircraft (commercial survey/camera drones)", "88", 10.00, 18.00, True),
    ("90041000", "Sunglasses and UV protective eyewear", "90", 20.00, 18.00, False),
    ("90183900", "Medical instruments and appliances (other)", "90", 7.50, 12.00, True),
    ("90211000", "Orthopaedic appliances, splints and prosthetic implants", "90", 5.00, 12.00, True),
    ("91021100", "Wrist-watches, electrically operated, mechanical display", "91", 20.00, 18.00, False),
    ("94036000", "Wooden furniture (other)", "94", 25.00, 18.00, False),
    ("95030030", "Plastic scale model toys and educational building blocks", "95", 70.00, 12.00, True),
    ("95066290", "Inflatable sports balls (footballs, basketballs)", "95", 20.00, 12.00, False),
    # Additional representative entries for demonstrations. Rates are sample
    # values; verify the current tariff schedule before any real declaration.
    ("03038900", "Frozen fish, other than fillets", "03", 30.00, 5.00, True),
    ("04022100", "Milk and cream, concentrated, sweetened", "04", 60.00, 5.00, True),
    ("04069000", "Cheese, other varieties", "04", 30.00, 12.00, True),
    ("07020000", "Fresh or chilled tomatoes", "07", 30.00, 5.00, True),
    ("07108000", "Frozen vegetables, uncooked or cooked by steaming", "07", 30.00, 5.00, True),
    ("08045020", "Fresh mangoes", "08", 30.00, 5.00, True),
    ("08109090", "Other fresh fruits", "08", 30.00, 5.00, True),
    ("09012190", "Roasted coffee, not decaffeinated", "09", 100.00, 5.00, True),
    ("10019910", "Wheat for food use", "10", 40.00, 5.00, True),
    ("11010000", "Wheat or meslin flour", "11", 30.00, 5.00, True),
    ("12019000", "Soya beans, whether or not broken", "12", 30.00, 5.00, True),
    ("15079010", "Refined soybean oil", "15", 20.00, 5.00, True),
    ("16041410", "Tuna, prepared or preserved", "16", 30.00, 12.00, True),
    ("18010000", "Cocoa beans, whole or broken", "18", 30.00, 5.00, False),
    ("19053100", "Sweet biscuits", "19", 30.00, 18.00, False),
    ("20029000", "Tomatoes prepared or preserved, other than whole", "20", 30.00, 12.00, False),
    ("20089900", "Fruit otherwise prepared or preserved", "20", 30.00, 12.00, True),
    ("21011110", "Instant coffee extracts and concentrates", "21", 30.00, 18.00, False),
    ("22030000", "Beer made from malt", "22", 150.00, 28.00, True),
    ("23099010", "Animal feed preparations", "23", 15.00, 5.00, False),
    ("25010090", "Salt, other than table salt", "25", 10.00, 18.00, False),
    ("27090000", "Crude petroleum oils", "27", 5.00, 18.00, False),
    ("28092010", "Phosphoric acid", "28", 7.50, 18.00, True),
    ("28141000", "Anhydrous ammonia", "28", 5.00, 18.00, True),
    ("28211000", "Iron oxides and hydroxides", "28", 7.50, 18.00, False),
    ("29051100", "Methanol", "29", 7.50, 18.00, True),
    ("29173600", "Terephthalic acid and its salts", "29", 7.50, 18.00, False),
    ("29224220", "Monosodium glutamate", "29", 7.50, 18.00, False),
    ("29304000", "Organo-sulphur compounds", "29", 7.50, 18.00, True),
    ("30021500", "Immunological products, measured or packaged for retail", "30", 10.00, 12.00, True),
    ("31052000", "Mineral or chemical fertilisers with nitrogen, phosphorus and potassium", "31", 5.00, 5.00, True),
    ("32081000", "Paints and varnishes based on polyesters", "32", 10.00, 18.00, False),
    ("32141000", "Glaziers' putty, resin cements and caulking compounds", "32", 10.00, 18.00, False),
    ("34022000", "Organic surface-active preparations for retail sale", "34", 10.00, 18.00, False),
    ("35061000", "Prepared glues and adhesives for retail sale", "35", 10.00, 18.00, False),
    ("36020000", "Prepared explosives, other than propellent powders", "36", 10.00, 18.00, True),
    ("37079000", "Photographic chemical preparations, other", "37", 10.00, 18.00, False),
    ("38140000", "Organic composite solvents and thinners", "38", 10.00, 18.00, True),
    ("39011000", "Polyethylene with specific gravity below 0.94", "39", 10.00, 18.00, False),
    ("39021000", "Polypropylene in primary forms", "39", 10.00, 18.00, False),
    ("39174000", "Plastic pipe fittings", "39", 10.00, 18.00, False),
    ("40082100", "Non-cellular rubber plates, sheets and strips", "40", 10.00, 18.00, False),
    ("42022100", "Handbags with an outer surface of leather", "42", 20.00, 18.00, False),
    ("44123300", "Plywood with specified tropical wood outer plies", "44", 10.00, 18.00, True),
    ("47032100", "Chemical wood pulp, coniferous, semi-bleached or bleached", "47", 5.00, 12.00, False),
    ("48191000", "Cartons, boxes and cases of corrugated paper or paperboard", "48", 10.00, 18.00, False),
    ("54023300", "Textured polyester filament yarn", "54", 10.00, 12.00, False),
    ("55032000", "Synthetic staple fibres of polyester, not carded or combed", "55", 10.00, 12.00, False),
    ("57024200", "Carpets and other textile floor coverings, man-made fibres", "57", 20.00, 12.00, False),
    ("60063200", "Knitted or crocheted fabrics of synthetic fibres, dyed", "60", 20.00, 12.00, False),
]


class Command(BaseCommand):
    help = "Seeds a representative subset of Indian Customs Tariff HS codes."

    def handle(self, *args, **options):
        created, updated = 0, 0
        for code, desc, chapter, duty, igst, restricted in HS_CODE_SEED_DATA:
            obj, was_created = HSCode.objects.update_or_create(
                hs_code=code,
                defaults=dict(
                    description=desc,
                    chapter=chapter,
                    duty_rate_percent=Decimal(str(duty)),
                    igst_rate_percent=Decimal(str(igst)),
                    is_restricted=restricted,
                ),
            )
            created += int(was_created)
            updated += int(not was_created)

        self.stdout.write(self.style.SUCCESS(
            f"HS code seed complete: {created} created, {updated} updated."
        ))
