"""Synthetic hospital database for trying talk2sql with "Upload SQLite".

Everything is randomly generated: no real patients, doctors or records.
Built-in patterns make the answers interesting:
  - monsoon (Jul–Oct) spike in dengue / malaria / typhoid admissions
  - ICU stays are longest and most expensive; Cardiology earns the most per admission
  - teleconsults have the highest no-show rate, Monday OPD is busiest
  - insurance covers a different share of the bill per provider; some bills stay pending

Run:  python -m talk2sql.samples.hospital              (writes data/hospital.db)
      python -m talk2sql.samples.hospital my_file.db
"""

from __future__ import annotations

import random
import sqlite3
import sys
from datetime import date, timedelta
from pathlib import Path

DEFAULT_PATH = Path("data") / "hospital.db"
START, END = date(2025, 1, 1), date(2026, 12, 15)

SCHEMA = """
CREATE TABLE departments (
    id            INTEGER PRIMARY KEY,
    name          TEXT NOT NULL UNIQUE,
    floor         INTEGER NOT NULL,
    beds          INTEGER NOT NULL
);

CREATE TABLE doctors (
    id                    INTEGER PRIMARY KEY,
    name                  TEXT NOT NULL,
    department_id         INTEGER NOT NULL REFERENCES departments(id),
    designation           TEXT NOT NULL CHECK (designation IN
                              ('Consultant', 'Senior Consultant', 'HOD', 'Resident')),
    experience_years      INTEGER NOT NULL,
    consultation_fee_inr  REAL NOT NULL,
    joined_date           DATE NOT NULL
);

CREATE TABLE patients (
    id                  INTEGER PRIMARY KEY,
    name                TEXT NOT NULL,
    gender              TEXT NOT NULL CHECK (gender IN ('Male', 'Female')),
    date_of_birth       DATE NOT NULL,
    blood_group         TEXT NOT NULL,
    city                TEXT NOT NULL,
    insurance_provider  TEXT,             -- NULL = self-pay
    registered_date     DATE NOT NULL
);

CREATE TABLE appointments (
    id                INTEGER PRIMARY KEY,
    patient_id        INTEGER NOT NULL REFERENCES patients(id),
    doctor_id         INTEGER NOT NULL REFERENCES doctors(id),
    appointment_date  DATE NOT NULL,
    visit_type        TEXT NOT NULL CHECK (visit_type IN ('New OPD', 'Follow-up', 'Teleconsult')),
    status            TEXT NOT NULL CHECK (status IN ('Completed', 'Cancelled', 'No-show')),
    fee_inr           REAL NOT NULL
);

CREATE TABLE admissions (
    id              INTEGER PRIMARY KEY,
    patient_id      INTEGER NOT NULL REFERENCES patients(id),
    doctor_id       INTEGER NOT NULL REFERENCES doctors(id),
    department_id   INTEGER NOT NULL REFERENCES departments(id),
    ward_type       TEXT NOT NULL CHECK (ward_type IN ('General', 'Semi-private', 'Private', 'ICU')),
    admit_date      DATE NOT NULL,
    discharge_date  DATE,                 -- NULL = still admitted
    diagnosis       TEXT NOT NULL,
    outcome         TEXT CHECK (outcome IN ('Recovered', 'Improved', 'Transferred', 'Readmitted'))
);

CREATE TABLE lab_tests (
    id            INTEGER PRIMARY KEY,
    patient_id    INTEGER NOT NULL REFERENCES patients(id),
    doctor_id     INTEGER NOT NULL REFERENCES doctors(id),
    test_name     TEXT NOT NULL,
    test_date     DATE NOT NULL,
    cost_inr      REAL NOT NULL,
    result_flag   TEXT NOT NULL CHECK (result_flag IN ('Normal', 'Abnormal', 'Critical'))
);

CREATE TABLE bills (
    id                     INTEGER PRIMARY KEY,
    patient_id             INTEGER NOT NULL REFERENCES patients(id),
    admission_id           INTEGER REFERENCES admissions(id),     -- inpatient bill
    appointment_id         INTEGER REFERENCES appointments(id),   -- outpatient bill
    bill_date              DATE NOT NULL,
    amount_inr             REAL NOT NULL,
    insurance_covered_inr  REAL NOT NULL,
    payment_status         TEXT NOT NULL CHECK (payment_status IN ('Paid', 'Partially paid', 'Pending')),
    payment_mode           TEXT CHECK (payment_mode IN ('UPI', 'Card', 'Cash', 'Insurance', 'Net banking'))
);

CREATE INDEX idx_appt_date ON appointments(appointment_date);
CREATE INDEX idx_appt_doctor ON appointments(doctor_id);
CREATE INDEX idx_adm_date ON admissions(admit_date);
CREATE INDEX idx_adm_dept ON admissions(department_id);
CREATE INDEX idx_lab_patient ON lab_tests(patient_id);
CREATE INDEX idx_bills_patient ON bills(patient_id);
"""

# name, floor, beds, typical diagnoses, (fee low, fee high), base daily inpatient cost
DEPARTMENTS = [
    ("General Medicine", 1, 60, ["Dengue fever", "Typhoid", "Malaria", "Viral fever",
                                 "Diabetes management", "Hypertension"], (500, 900), 4500),
    ("Cardiology", 3, 40, ["Coronary artery disease", "Heart failure", "Arrhythmia",
                           "Myocardial infarction"], (1000, 1800), 9500),
    ("Orthopaedics", 2, 35, ["Fracture - femur", "Knee replacement", "Spinal disc herniation",
                             "Fracture - wrist"], (800, 1400), 7000),
    ("Neurology", 4, 25, ["Stroke", "Epilepsy", "Migraine", "Parkinson's disease"],
     (1000, 1700), 8500),
    ("Paediatrics", 1, 30, ["Bronchiolitis", "Gastroenteritis", "Dengue fever", "Pneumonia"],
     (600, 1000), 4000),
    ("Obstetrics & Gynaecology", 2, 30, ["Normal delivery", "C-section delivery", "PCOS",
                                          "Ectopic pregnancy"], (700, 1200), 6000),
    ("Pulmonology", 3, 20, ["Pneumonia", "COPD exacerbation", "Asthma", "Tuberculosis"],
     (800, 1300), 6500),
    ("Nephrology", 4, 18, ["Chronic kidney disease", "Acute kidney injury", "Kidney stones"],
     (900, 1500), 8000),
    ("Oncology", 5, 22, ["Breast cancer", "Lung cancer", "Oral cancer", "Leukaemia"],
     (1200, 2000), 11000),
    ("Gastroenterology", 3, 20, ["Liver cirrhosis", "Pancreatitis", "GI bleeding",
                                 "Hepatitis B"], (900, 1500), 7500),
    ("Dermatology", 2, 6, ["Psoriasis", "Cellulitis", "Severe eczema"], (600, 1000), 3500),
    ("ENT", 2, 10, ["Tonsillectomy", "Sinusitis", "Hearing loss"], (600, 1000), 4000),
]
MONSOON_DIAGNOSES = {"Dengue fever", "Malaria", "Typhoid", "Gastroenteritis", "Pneumonia"}
LAB_TESTS = [("Complete Blood Count", 350), ("Lipid Profile", 650), ("HbA1c", 550),
             ("Liver Function Test", 800), ("Kidney Function Test", 750),
             ("Thyroid Profile", 600), ("Dengue NS1 Antigen", 900), ("Malaria Antigen", 450),
             ("Chest X-ray", 500), ("ECG", 300), ("2D Echo", 2200), ("MRI Brain", 7500),
             ("CT Chest", 5500), ("Urine Routine", 200), ("Vitamin D", 1200), ("Troponin I", 1100)]
CITIES = ["Hyderabad", "Secunderabad", "Warangal", "Vijayawada", "Guntur", "Visakhapatnam",
          "Nellore", "Karimnagar", "Khammam", "Nizamabad", "Kurnool", "Tirupati"]
FIRST_M = ["Aarav", "Rahul", "Vikram", "Karthik", "Arjun", "Rohan", "Sai", "Aditya", "Ravi",
           "Srinivas", "Venkat", "Mahesh", "Suresh", "Kiran", "Harsha", "Naveen", "Pranav", "Anil"]
FIRST_F = ["Diya", "Sneha", "Ananya", "Priya", "Meera", "Lakshmi", "Kavya", "Nisha", "Pooja",
           "Swathi", "Divya", "Keerthi", "Bhavana", "Sravani", "Harika", "Lavanya", "Anusha"]
LAST = ["Reddy", "Rao", "Naidu", "Sharma", "Varma", "Chowdary", "Goud", "Iyer", "Patel",
        "Kumar", "Nair", "Yadav", "Shetty", "Murthy", "Prasad", "Raju"]
INSURERS = [("Star Health", .82), ("HDFC ERGO", .78), ("ICICI Lombard", .75),
            ("Niva Bupa", .80), ("Aarogyasri (Govt)", .95), ("CGHS (Govt)", .90)]
WARD_MULTIPLIER = {"General": 1.0, "Semi-private": 1.5, "Private": 2.2, "ICU": 3.8}


def _day(rng: random.Random, start: date = START, end: date = END) -> date:
    return start + timedelta(days=rng.randint(0, (end - start).days))


def _seasonal_day(rng: random.Random, monsoon: bool) -> date:
    """Monsoon diagnoses cluster in Jul–Oct."""
    if monsoon and rng.random() < .7:
        return date(rng.choice([2025, 2026]), rng.choice([7, 8, 9, 10]), rng.randint(1, 28))
    return _day(rng)


def _registered_patient(rng: random.Random, patients: list[tuple], on: date) -> int:
    """A random patient already registered on the given date (keeps seasonal dates intact)."""
    for _ in range(50):
        pid = rng.randint(1, len(patients))
        if date.fromisoformat(patients[pid - 1][7]) <= on:
            return pid
    return min(range(1, len(patients) + 1), key=lambda i: patients[i - 1][7])


def build(path: Path | str = DEFAULT_PATH, *, seed: int = 7, n_patients: int = 1500,
          n_appointments: int = 8000, n_admissions: int = 1200, n_lab_tests: int = 5000) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.unlink()
    rng = random.Random(seed)
    con = sqlite3.connect(path)
    try:
        con.executescript(SCHEMA)

        # ---- departments & doctors
        con.executemany("INSERT INTO departments VALUES (?,?,?,?)",
                        [(i, d[0], d[1], d[2]) for i, d in enumerate(DEPARTMENTS, 1)])
        doctors, dept_doctors, did = [], {}, 0
        for dept_id, (_, _, beds, _, (lo, hi), _) in enumerate(DEPARTMENTS, 1):
            for k in range(max(2, beds // 10)):
                did += 1
                desig = "HOD" if k == 0 else rng.choices(
                    ["Senior Consultant", "Consultant", "Resident"], [3, 5, 2])[0]
                exp = {"HOD": rng.randint(18, 32), "Senior Consultant": rng.randint(10, 20),
                       "Consultant": rng.randint(4, 12), "Resident": rng.randint(1, 4)}[desig]
                fee = round(lo + (hi - lo) * min(1, exp / 25) + rng.choice([0, 50, 100]), -1)
                if desig == "Resident":
                    fee = lo * .6
                gender_first = rng.choice(FIRST_M + FIRST_F)
                doctors.append((did, f"Dr. {gender_first} {rng.choice(LAST)}", dept_id, desig, exp,
                                float(fee), _day(rng, date(2008, 1, 1), date(2024, 12, 31)).isoformat()))
                dept_doctors.setdefault(dept_id, []).append(did)
        con.executemany("INSERT INTO doctors VALUES (?,?,?,?,?,?,?)", doctors)
        fee_of = {d[0]: d[5] for d in doctors}
        dept_of = {d[0]: d[2] for d in doctors}

        # ---- patients
        blood = (["O+"] * 37 + ["B+"] * 32 + ["A+"] * 22 + ["AB+"] * 7
                 + ["O-", "B-", "A-", "AB-"])
        patients = []
        for pid in range(1, n_patients + 1):
            gender = rng.choice(["Male", "Female"])
            first = rng.choice(FIRST_M if gender == "Male" else FIRST_F)
            age = min(90, max(0, int(rng.gauss(42, 20))))
            dob = date(2026 - age, rng.randint(1, 12), rng.randint(1, 28))
            ins = rng.choices([None] + [i[0] for i in INSURERS], [35, 14, 10, 9, 8, 16, 8])[0]
            patients.append((pid, f"{first} {rng.choice(LAST)}", gender, dob.isoformat(),
                             rng.choice(blood), rng.choices(CITIES, [30, 10] + [6] * 10)[0], ins,
                             _day(rng, START, END - timedelta(days=60)).isoformat()))
        con.executemany("INSERT INTO patients VALUES (?,?,?,?,?,?,?,?)", patients)
        coverage = {name: share for name, share in INSURERS}

        bills: list[tuple] = []

        def bill(pid: int, amount: float, when: date, adm=None, appt=None) -> None:
            ins = patients[pid - 1][6]
            covered = round(amount * coverage[ins] * rng.uniform(.9, 1), 2) if ins else 0.0
            status = rng.choices(["Paid", "Partially paid", "Pending"],
                                 [80, 8, 12] if ins else [88, 5, 7])[0]
            if when > END - timedelta(days=20):
                status = rng.choices(["Pending", "Paid"], [6, 4])[0]   # recent bills still open
            mode = None if status == "Pending" else (
                "Insurance" if covered and rng.random() < .6
                else rng.choices(["UPI", "Card", "Cash", "Net banking"], [50, 25, 15, 10])[0])
            bills.append((len(bills) + 1, pid, adm, appt, when.isoformat(), round(amount, 2),
                          covered, status, mode))

        # ---- appointments (OPD)
        appts = []
        for aid in range(1, n_appointments + 1):
            pid = rng.randint(1, n_patients)
            reg = date.fromisoformat(patients[pid - 1][7])
            when = _day(rng, reg, END)
            if when.weekday() == 6 and rng.random() < .8:       # few Sunday clinics
                when += timedelta(days=1)
            if when.weekday() != 0 and rng.random() < .05:      # Mondays are busiest
                when -= timedelta(days=when.weekday())
            when = max(when, reg)
            doc = rng.choice(doctors)[0]
            vtype = rng.choices(["New OPD", "Follow-up", "Teleconsult"], [5, 4, 2])[0]
            status = rng.choices(["Completed", "Cancelled", "No-show"],
                                 {"New OPD": [86, 8, 6], "Follow-up": [82, 8, 10],
                                  "Teleconsult": [72, 10, 18]}[vtype])[0]
            fee = fee_of[doc] * {"New OPD": 1, "Follow-up": .5, "Teleconsult": .7}[vtype]
            appts.append((aid, pid, doc, when.isoformat(), vtype, status, round(fee, 2)))
            if status == "Completed":
                bill(pid, fee, when, appt=aid)
        con.executemany("INSERT INTO appointments VALUES (?,?,?,?,?,?,?)", appts)

        # ---- admissions (IPD)
        admissions = []
        for adm_id in range(1, n_admissions + 1):
            dept_id = rng.choices(range(1, len(DEPARTMENTS) + 1),
                                  [d[2] for d in DEPARTMENTS])[0]
            name, _, _, diagnoses, _, daily = DEPARTMENTS[dept_id - 1]
            diagnosis = rng.choice(diagnoses)
            monsoon = diagnosis in MONSOON_DIAGNOSES
            admit = _seasonal_day(rng, monsoon)
            pid = _registered_patient(rng, patients, admit)
            admit = max(admit, date.fromisoformat(patients[pid - 1][7]))  # rare fallback case
            severe = diagnosis in {"Myocardial infarction", "Stroke", "Heart failure",
                                   "Acute kidney injury", "Leukaemia", "GI bleeding"}
            ward = rng.choices(["General", "Semi-private", "Private", "ICU"],
                               [15, 25, 20, 40] if severe else [45, 30, 20, 5])[0]
            stay = max(1, int(rng.gauss(9 if ward == "ICU" else 4, 3 if ward == "ICU" else 2)))
            if dept_id == 9:                                     # oncology: longer stays
                stay += rng.randint(2, 6)
            discharge = admit + timedelta(days=stay)
            current = discharge > END
            outcome = None if current else rng.choices(
                ["Recovered", "Improved", "Transferred", "Readmitted"], [62, 25, 5, 8])[0]
            doc = rng.choice(dept_doctors[dept_id])
            admissions.append((adm_id, pid, doc, dept_id, ward, admit.isoformat(),
                               None if current else discharge.isoformat(), diagnosis, outcome))
            if not current:
                amount = daily * WARD_MULTIPLIER[ward] * stay * rng.uniform(.85, 1.25)
                if diagnosis in {"Knee replacement", "C-section delivery", "Tonsillectomy"}:
                    amount += rng.uniform(40000, 180000)        # procedure cost
                bill(pid, amount, discharge, adm=adm_id)
        con.executemany("INSERT INTO admissions VALUES (?,?,?,?,?,?,?,?,?)", admissions)

        # ---- lab tests
        labs = []
        for lid in range(1, n_lab_tests + 1):
            test, cost = rng.choices(LAB_TESTS, [14, 8, 7, 6, 6, 6, 5, 4, 8, 8, 3, 2, 2, 9, 5, 3])[0]
            when = _seasonal_day(rng, test in {"Dengue NS1 Antigen", "Malaria Antigen"})
            pid = _registered_patient(rng, patients, when)
            when = max(when, date.fromisoformat(patients[pid - 1][7]))
            flag = rng.choices(["Normal", "Abnormal", "Critical"], [68, 27, 5])[0]
            if test in {"Dengue NS1 Antigen", "Malaria Antigen"} and when.month in (7, 8, 9, 10):
                flag = rng.choices(["Normal", "Abnormal", "Critical"], [45, 45, 10])[0]
            labs.append((lid, pid, rng.choice(doctors)[0], test, when.isoformat(),
                         float(cost), flag))
        con.executemany("INSERT INTO lab_tests VALUES (?,?,?,?,?,?,?)", labs)

        con.executemany("INSERT INTO bills VALUES (?,?,?,?,?,?,?,?,?)", bills)
        con.commit()
        con.execute("VACUUM")
    finally:
        con.close()
    return path


EXAMPLE_QUESTIONS = [
    "Which department earns the most revenue from admissions?",
    "Monthly dengue admissions in 2025 and 2026",
    "Average length of stay by ward type",
    "No-show rate by visit type",
    "Top 5 doctors by number of completed appointments",
    "How much is pending in unpaid bills, by insurance provider?",
    "Which lab tests most often come back Critical?",
    "How many patients are currently admitted, by department?",
    "Readmission rate by department",
    "Busiest day of the week for OPD appointments",
]


if __name__ == "__main__":
    out = build(sys.argv[1] if len(sys.argv) > 1 else DEFAULT_PATH)
    print(f"Synthetic hospital database written to {out}")
