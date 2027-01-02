"""Domain catalogue for the schema generator.

Column kinds:
  pk                              INTEGER PRIMARY KEY
  fk <parent>                     INTEGER REFERENCES parent(id), nullable or not per schema
  int (lo, hi)                    INTEGER with a range CHECK
  money (lo, hi)                  DECIMAL(10,2) with a range CHECK
  enum [values]                   VARCHAR with an IN CHECK
  text <pool>                     VARCHAR of words
  code <prefix>                   VARCHAR codes such as 'KX-104'; sometimes COLLATE NOCASE, sometimes UNIQUE
  date (lo, hi)                   DATE with a range CHECK
  ts (lo, hi)                     TIMESTAMP
  flag                            BOOLEAN
Table checks: ("le", a, b) means CHECK (a <= b).
Assertions: ("sum_zero", child, fk, col), ("max_children", child, fk, n),
            ("after_parent", child, fk, cdate, parent, pdate), ("sum_le_parent", child, fk, col, parent, pcol),
            ("one_value", child, fk, col, value).
"""

WORDS = {
    "people": [
        "Ana",
        "Ben",
        "Cai",
        "Dee",
        "Eli",
        "Fay",
        "Gus",
        "Hal",
        "Ida",
        "Jo",
        "Kim",
        "Lou",
        "Mia",
        "Ned",
        "Ola",
        "Pia",
        "Quin",
        "Rae",
        "Sol",
        "Tia",
        "Uma",
        "Vic",
        "Wen",
        "Xan",
        "Yuri",
        "Zoe",
    ],
    "places": [
        "Ash",
        "Birch",
        "Cedar",
        "Dale",
        "Elm",
        "Fern",
        "Glen",
        "Hill",
        "Isle",
        "Juniper",
        "Knoll",
        "Lake",
        "Moor",
        "North",
        "Oak",
        "Pine",
        "Quay",
        "Ridge",
        "Stone",
        "Vale",
    ],
    "things": [
        "alpha",
        "bravo",
        "delta",
        "echo",
        "gamma",
        "kilo",
        "lima",
        "omega",
        "sigma",
        "tango",
        "zulu",
        "amber",
        "coral",
        "ivory",
        "jade",
        "onyx",
        "pearl",
        "ruby",
    ],
    "notes": [
        "ok",
        "late",
        "check",
        "urgent",
        "hold",
        "fixed",
        "retry",
        "n/a",
        "see memo",
        "dup",
        "manual",
        "auto",
        "split",
        "partial",
    ],
}

D = {}

# ------------------------------------------------------------------ domains of the graded schemas
D["ledger"] = {
    "tables": [
        (
            "cost_centers",
            [
                ("id", "pk"),
                ("code", "code", "CC"),
                ("name", "text", "places"),
                ("budget", "money", (0, 500000)),
                ("region", "enum", ["north", "south", "east", "west"]),
            ],
            [],
        ),
        (
            "periods",
            [
                ("id", "pk"),
                ("label", "code", "P"),
                ("starts_on", "date", ("2022-01-01", "2026-12-31")),
                ("ends_on", "date", ("2022-01-01", "2026-12-31")),
                ("is_closed", "flag"),
            ],
            [("le", "starts_on", "ends_on")],
        ),
        (
            "accounts",
            [
                ("id", "pk"),
                ("number", "int", (1000, 9999)),
                ("name", "text", "things"),
                ("kind", "enum", ["asset", "liability", "equity", "income", "expense"]),
                ("center_id", "fk", "cost_centers"),
                ("opened_on", "date", ("2015-01-01", "2026-12-31")),
            ],
            [],
        ),
        (
            "journal_entries",
            [
                ("id", "pk"),
                ("period_id", "fk", "periods"),
                ("posted_on", "date", ("2022-01-01", "2026-12-31")),
                ("memo", "text", "notes"),
                ("status", "enum", ["draft", "posted", "void"]),
                ("created_at", "ts", ("2022-01-01", "2026-12-31")),
            ],
            [],
        ),
        (
            "entry_lines",
            [
                ("id", "pk"),
                ("entry_id", "fk", "journal_entries"),
                ("account_id", "fk", "accounts"),
                ("amount", "money", (-50000, 50000)),
                ("line_no", "int", (1, 20)),
            ],
            [],
        ),
        (
            "budgets",
            [
                ("id", "pk"),
                ("account_id", "fk", "accounts"),
                ("period_id", "fk", "periods"),
                ("planned", "money", (0, 200000)),
                ("revised", "money", (0, 200000)),
            ],
            [],
        ),
        (
            "approvals",
            [
                ("id", "pk"),
                ("entry_id", "fk", "journal_entries"),
                ("approver", "text", "people"),
                ("approved_on", "date", ("2022-01-01", "2026-12-31")),
                ("level", "int", (1, 3)),
            ],
            [],
        ),
    ],
    "assertions": [
        ("sum_zero", "entry_lines", "entry_id", "amount"),
        ("max_children", "approvals", "entry_id", 2),
        (
            "after_parent",
            "approvals",
            "entry_id",
            "approved_on",
            "journal_entries",
            "posted_on",
        ),
    ],
}
D["shipments"] = {
    "tables": [
        (
            "carriers",
            [
                ("id", "pk"),
                ("code", "code", "CR"),
                ("name", "text", "things"),
                ("rating", "int", (1, 5)),
                ("active", "flag"),
            ],
            [],
        ),
        (
            "depots",
            [
                ("id", "pk"),
                ("name", "text", "places"),
                ("capacity", "int", (10, 500)),
                ("zone", "enum", ["A", "B", "C", "D"]),
            ],
            [],
        ),
        (
            "shipments",
            [
                ("id", "pk"),
                ("carrier_id", "fk", "carriers"),
                ("origin_id", "fk", "depots"),
                ("shipped_on", "date", ("2023-01-01", "2026-12-31")),
                ("due_on", "date", ("2023-01-01", "2026-12-31")),
                ("weight_kg", "money", (0, 20000)),
                ("status", "enum", ["booked", "transit", "delivered", "lost"]),
            ],
            [("le", "shipped_on", "due_on")],
        ),
        (
            "parcels",
            [
                ("id", "pk"),
                ("shipment_id", "fk", "shipments"),
                ("tracking", "code", "TR"),
                ("weight_kg", "money", (0, 500)),
                ("fragile", "flag"),
            ],
            [],
        ),
        (
            "scans",
            [
                ("id", "pk"),
                ("parcel_id", "fk", "parcels"),
                ("depot_id", "fk", "depots"),
                ("scanned_at", "ts", ("2023-01-01", "2026-12-31")),
                ("event", "enum", ["in", "out", "held"]),
            ],
            [],
        ),
        (
            "claims",
            [
                ("id", "pk"),
                ("shipment_id", "fk", "shipments"),
                ("amount", "money", (0, 10000)),
                ("filed_on", "date", ("2023-01-01", "2026-12-31")),
                ("approved", "flag"),
            ],
            [],
        ),
        (
            "rates",
            [
                ("id", "pk"),
                ("carrier_id", "fk", "carriers"),
                ("zone", "enum", ["A", "B", "C", "D"]),
                ("per_kg", "money", (0, 100)),
                ("min_charge", "money", (0, 500)),
            ],
            [],
        ),
    ],
    "assertions": [
        (
            "sum_le_parent",
            "parcels",
            "shipment_id",
            "weight_kg",
            "shipments",
            "weight_kg",
        ),
        (
            "after_parent",
            "claims",
            "shipment_id",
            "filed_on",
            "shipments",
            "shipped_on",
        ),
        ("max_children", "scans", "parcel_id", 3),
    ],
}
D["payroll"] = {
    "tables": [
        (
            "departments",
            [
                ("id", "pk"),
                ("code", "code", "DP"),
                ("name", "text", "things"),
                ("headcount_cap", "int", (1, 50)),
            ],
            [],
        ),
        (
            "employees",
            [
                ("id", "pk"),
                ("dept_id", "fk", "departments"),
                ("name", "text", "people"),
                ("grade", "int", (1, 9)),
                ("hired_on", "date", ("2010-01-01", "2026-12-31")),
                ("salary", "money", (20000, 250000)),
                ("contract", "enum", ["full", "part", "temp"]),
            ],
            [],
        ),
        (
            "pay_runs",
            [
                ("id", "pk"),
                ("period_start", "date", ("2024-01-01", "2026-12-31")),
                ("period_end", "date", ("2024-01-01", "2026-12-31")),
                ("paid_on", "date", ("2024-01-01", "2026-12-31")),
                ("closed", "flag"),
            ],
            [("le", "period_start", "period_end")],
        ),
        (
            "payslips",
            [
                ("id", "pk"),
                ("run_id", "fk", "pay_runs"),
                ("employee_id", "fk", "employees"),
                ("gross", "money", (0, 30000)),
                ("net", "money", (0, 30000)),
                ("hours", "int", (0, 300)),
            ],
            [("le", "net", "gross")],
        ),
        (
            "deductions",
            [
                ("id", "pk"),
                ("payslip_id", "fk", "payslips"),
                ("kind", "enum", ["tax", "pension", "union", "loan"]),
                ("amount", "money", (0, 10000)),
            ],
            [],
        ),
        (
            "leaves",
            [
                ("id", "pk"),
                ("employee_id", "fk", "employees"),
                ("starts_on", "date", ("2024-01-01", "2026-12-31")),
                ("ends_on", "date", ("2024-01-01", "2026-12-31")),
                ("kind", "enum", ["sick", "annual", "unpaid"]),
            ],
            [("le", "starts_on", "ends_on")],
        ),
        (
            "bonuses",
            [
                ("id", "pk"),
                ("employee_id", "fk", "employees"),
                ("amount", "money", (0, 20000)),
                ("awarded_on", "date", ("2020-01-01", "2026-12-31")),
            ],
            [],
        ),
    ],
    "assertions": [
        ("sum_le_parent", "deductions", "payslip_id", "amount", "payslips", "gross"),
        ("max_children", "leaves", "employee_id", 3),
        (
            "after_parent",
            "bonuses",
            "employee_id",
            "awarded_on",
            "employees",
            "hired_on",
        ),
    ],
}
D["clinics"] = {
    "tables": [
        (
            "clinics",
            [
                ("id", "pk"),
                ("name", "text", "places"),
                ("code", "code", "CL"),
                ("beds", "int", (0, 80)),
                ("opened_on", "date", ("2000-01-01", "2026-12-31")),
            ],
            [],
        ),
        (
            "clinicians",
            [
                ("id", "pk"),
                ("clinic_id", "fk", "clinics"),
                ("name", "text", "people"),
                ("role", "enum", ["gp", "nurse", "surgeon", "therapist"]),
                ("licensed_on", "date", ("1995-01-01", "2026-12-31")),
            ],
            [],
        ),
        (
            "patients",
            [
                ("id", "pk"),
                ("name", "text", "people"),
                ("born_on", "date", ("1930-01-01", "2025-12-31")),
                ("mrn", "code", "MR"),
                ("insured", "flag"),
            ],
            [],
        ),
        (
            "appointments",
            [
                ("id", "pk"),
                ("patient_id", "fk", "patients"),
                ("clinician_id", "fk", "clinicians"),
                ("starts_at", "ts", ("2024-01-01", "2026-12-31")),
                ("minutes", "int", (5, 120)),
                ("status", "enum", ["booked", "seen", "missed", "cancelled"]),
            ],
            [],
        ),
        (
            "prescriptions",
            [
                ("id", "pk"),
                ("appointment_id", "fk", "appointments"),
                ("drug", "text", "things"),
                ("dose_mg", "int", (1, 1000)),
                ("refills", "int", (0, 5)),
            ],
            [],
        ),
        (
            "invoices",
            [
                ("id", "pk"),
                ("appointment_id", "fk", "appointments"),
                ("amount", "money", (0, 5000)),
                ("paid", "money", (0, 5000)),
                ("issued_on", "date", ("2024-01-01", "2026-12-31")),
            ],
            [("le", "paid", "amount")],
        ),
        (
            "referrals",
            [
                ("id", "pk"),
                ("patient_id", "fk", "patients"),
                ("to_clinic_id", "fk", "clinics"),
                ("made_on", "date", ("2024-01-01", "2026-12-31")),
                ("urgent", "flag"),
            ],
            [],
        ),
    ],
    "assertions": [
        ("max_children", "prescriptions", "appointment_id", 3),
        ("one_value", "appointments", "patient_id", "status", "booked"),
        ("after_parent", "referrals", "patient_id", "made_on", "patients", "born_on"),
    ],
}
D["rentals"] = {
    "tables": [
        (
            "owners",
            [
                ("id", "pk"),
                ("name", "text", "people"),
                ("code", "code", "OW"),
                ("verified", "flag"),
            ],
            [],
        ),
        (
            "properties",
            [
                ("id", "pk"),
                ("owner_id", "fk", "owners"),
                ("street", "text", "places"),
                ("rooms", "int", (1, 8)),
                ("rent", "money", (300, 9000)),
                ("kind", "enum", ["flat", "house", "studio", "room"]),
            ],
            [],
        ),
        (
            "tenants",
            [
                ("id", "pk"),
                ("name", "text", "people"),
                ("score", "int", (300, 850)),
                ("ref", "code", "TN"),
            ],
            [],
        ),
        (
            "leases",
            [
                ("id", "pk"),
                ("property_id", "fk", "properties"),
                ("tenant_id", "fk", "tenants"),
                ("starts_on", "date", ("2022-01-01", "2026-12-31")),
                ("ends_on", "date", ("2022-01-01", "2027-12-31")),
                ("deposit", "money", (0, 20000)),
            ],
            [("le", "starts_on", "ends_on")],
        ),
        (
            "payments",
            [
                ("id", "pk"),
                ("lease_id", "fk", "leases"),
                ("paid_on", "date", ("2022-01-01", "2027-12-31")),
                ("amount", "money", (0, 9000)),
                ("method", "enum", ["card", "bank", "cash"]),
            ],
            [],
        ),
        (
            "inspections",
            [
                ("id", "pk"),
                ("property_id", "fk", "properties"),
                ("done_on", "date", ("2022-01-01", "2026-12-31")),
                ("rating", "int", (1, 5)),
                ("notes", "text", "notes"),
            ],
            [],
        ),
        (
            "repairs",
            [
                ("id", "pk"),
                ("property_id", "fk", "properties"),
                ("cost", "money", (0, 15000)),
                ("reported_at", "ts", ("2022-01-01", "2026-12-31")),
                ("urgent", "flag"),
            ],
            [],
        ),
    ],
    "assertions": [
        ("after_parent", "payments", "lease_id", "paid_on", "leases", "starts_on"),
        ("max_children", "inspections", "property_id", 2),
        ("sum_le_parent", "payments", "lease_id", "amount", "leases", "deposit"),
    ],
}

# ------------------------------------------------------------------ domains of the sample schemas
D["library"] = {
    "tables": [
        (
            "branches",
            [
                ("id", "pk"),
                ("name", "text", "places"),
                ("code", "code", "BR"),
                ("seats", "int", (0, 300)),
            ],
            [],
        ),
        (
            "authors",
            [
                ("id", "pk"),
                ("name", "text", "people"),
                ("born_on", "date", ("1900-01-01", "2005-12-31")),
            ],
            [],
        ),
        (
            "books",
            [
                ("id", "pk"),
                ("author_id", "fk", "authors"),
                ("title", "text", "things"),
                ("isbn", "code", "IS"),
                ("pages", "int", (10, 2000)),
                ("genre", "enum", ["novel", "poetry", "history", "science"]),
            ],
            [],
        ),
        (
            "members",
            [
                ("id", "pk"),
                ("branch_id", "fk", "branches"),
                ("name", "text", "people"),
                ("joined_on", "date", ("2010-01-01", "2026-12-31")),
                ("premium", "flag"),
            ],
            [],
        ),
        (
            "loans",
            [
                ("id", "pk"),
                ("book_id", "fk", "books"),
                ("member_id", "fk", "members"),
                ("out_on", "date", ("2024-01-01", "2026-12-31")),
                ("back_on", "date", ("2024-01-01", "2026-12-31")),
                ("fine", "money", (0, 100)),
            ],
            [("le", "out_on", "back_on")],
        ),
        (
            "holds",
            [
                ("id", "pk"),
                ("book_id", "fk", "books"),
                ("member_id", "fk", "members"),
                ("placed_at", "ts", ("2024-01-01", "2026-12-31")),
                ("queue_no", "int", (1, 9)),
            ],
            [],
        ),
        (
            "events",
            [
                ("id", "pk"),
                ("branch_id", "fk", "branches"),
                ("title", "text", "notes"),
                ("held_on", "date", ("2024-01-01", "2026-12-31")),
                ("attendance", "int", (0, 300)),
            ],
            [],
        ),
    ],
    "assertions": [
        ("max_children", "loans", "member_id", 3),
        ("after_parent", "loans", "member_id", "out_on", "members", "joined_on"),
    ],
}
D["restaurant"] = {
    "tables": [
        (
            "dining_tables",
            [
                ("id", "pk"),
                ("label", "code", "T"),
                ("seats", "int", (1, 12)),
                ("outdoor", "flag"),
            ],
            [],
        ),
        (
            "staff",
            [
                ("id", "pk"),
                ("name", "text", "people"),
                ("role", "enum", ["chef", "waiter", "host"]),
                ("wage", "money", (10, 60)),
            ],
            [],
        ),
        (
            "dishes",
            [
                ("id", "pk"),
                ("name", "text", "things"),
                ("price", "money", (1, 120)),
                ("course", "enum", ["starter", "main", "dessert", "drink"]),
                ("vegan", "flag"),
            ],
            [],
        ),
        (
            "orders",
            [
                ("id", "pk"),
                ("table_id", "fk", "dining_tables"),
                ("waiter_id", "fk", "staff"),
                ("opened_at", "ts", ("2025-01-01", "2026-12-31")),
                ("guests", "int", (1, 12)),
                ("tip", "money", (0, 500)),
            ],
            [],
        ),
        (
            "order_items",
            [
                ("id", "pk"),
                ("order_id", "fk", "orders"),
                ("dish_id", "fk", "dishes"),
                ("qty", "int", (1, 10)),
                ("comped", "flag"),
            ],
            [],
        ),
        (
            "shifts",
            [
                ("id", "pk"),
                ("staff_id", "fk", "staff"),
                ("work_on", "date", ("2025-01-01", "2026-12-31")),
                ("hours", "int", (1, 12)),
            ],
            [],
        ),
    ],
    "assertions": [("max_children", "order_items", "order_id", 4)],
}
D["school"] = {
    "tables": [
        (
            "rooms",
            [("id", "pk"), ("code", "code", "RM"), ("capacity", "int", (5, 120))],
            [],
        ),
        (
            "teachers",
            [
                ("id", "pk"),
                ("name", "text", "people"),
                ("hired_on", "date", ("2000-01-01", "2026-12-31")),
                ("subject", "enum", ["math", "art", "music", "biology", "history"]),
            ],
            [],
        ),
        (
            "courses",
            [
                ("id", "pk"),
                ("teacher_id", "fk", "teachers"),
                ("room_id", "fk", "rooms"),
                ("title", "text", "things"),
                ("credits", "int", (1, 6)),
                ("starts_on", "date", ("2025-01-01", "2026-12-31")),
            ],
            [],
        ),
        (
            "students",
            [
                ("id", "pk"),
                ("name", "text", "people"),
                ("born_on", "date", ("2005-01-01", "2020-12-31")),
                ("school_year", "int", (1, 12)),
                ("boarder", "flag"),
            ],
            [],
        ),
        (
            "enrollments",
            [
                ("id", "pk"),
                ("student_id", "fk", "students"),
                ("course_id", "fk", "courses"),
                ("grade", "int", (0, 100)),
                ("enrolled_on", "date", ("2025-01-01", "2026-12-31")),
            ],
            [],
        ),
        (
            "absences",
            [
                ("id", "pk"),
                ("student_id", "fk", "students"),
                ("absent_on", "date", ("2025-01-01", "2026-12-31")),
                ("excused", "flag"),
            ],
            [],
        ),
    ],
    "assertions": [
        ("max_children", "enrollments", "student_id", 4),
        (
            "after_parent",
            "enrollments",
            "course_id",
            "enrolled_on",
            "courses",
            "starts_on",
        ),
    ],
}
D["sports"] = {
    "tables": [
        (
            "venues",
            [
                ("id", "pk"),
                ("name", "text", "places"),
                ("capacity", "int", (100, 90000)),
                ("indoor", "flag"),
            ],
            [],
        ),
        (
            "teams",
            [
                ("id", "pk"),
                ("name", "text", "things"),
                ("code", "code", "TM"),
                ("founded_on", "date", ("1900-01-01", "2020-12-31")),
                ("home_id", "fk", "venues"),
            ],
            [],
        ),
        (
            "players",
            [
                ("id", "pk"),
                ("team_id", "fk", "teams"),
                ("name", "text", "people"),
                ("shirt", "int", (1, 99)),
                ("line_role", "enum", ["gk", "def", "mid", "fwd"]),
                ("salary", "money", (0, 900000)),
            ],
            [],
        ),
        (
            "matches",
            [
                ("id", "pk"),
                ("home_team_id", "fk", "teams"),
                ("venue_id", "fk", "venues"),
                ("played_on", "date", ("2024-01-01", "2026-12-31")),
                ("home_goals", "int", (0, 15)),
                ("away_goals", "int", (0, 15)),
            ],
            [],
        ),
        (
            "goals",
            [
                ("id", "pk"),
                ("match_id", "fk", "matches"),
                ("player_id", "fk", "players"),
                ("minute_no", "int", (1, 120)),
                ("penalty", "flag"),
            ],
            [],
        ),
        (
            "injuries",
            [
                ("id", "pk"),
                ("player_id", "fk", "players"),
                ("since_on", "date", ("2024-01-01", "2026-12-31")),
                ("until_on", "date", ("2024-01-01", "2026-12-31")),
            ],
            [("le", "since_on", "until_on")],
        ),
    ],
    "assertions": [("max_children", "goals", "match_id", 5)],
}

HIDDEN_DOMAINS = ["ledger", "shipments", "payroll", "clinics", "rentals"]
SAMPLE_DOMAINS = ["library", "restaurant", "school", "sports"]
