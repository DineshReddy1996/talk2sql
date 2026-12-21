from talk2sql import run_query
from talk2sql.samples.hospital import build


def test_hospital_db_is_consistent(tmp_path):
    db = build(tmp_path / "h.db", n_patients=300, n_appointments=1500, n_admissions=300,
               n_lab_tests=800)
    q = lambda sql: run_query(db, sql).rows[0][0]  # noqa: E731
    assert q("SELECT COUNT(*) FROM departments") == 12
    # referential integrity
    assert q("SELECT COUNT(*) FROM admissions a LEFT JOIN patients p ON p.id = a.patient_id "
             "WHERE p.id IS NULL") == 0
    assert q("SELECT COUNT(*) FROM admissions a JOIN doctors d ON d.id = a.doctor_id "
             "WHERE d.department_id <> a.department_id") == 0
    assert q("SELECT COUNT(*) FROM bills WHERE admission_id IS NULL AND appointment_id IS NULL") == 0
    # time sanity
    assert q("SELECT COUNT(*) FROM admissions a JOIN patients p ON p.id = a.patient_id "
             "WHERE a.admit_date < p.registered_date") == 0
    assert q("SELECT COUNT(*) FROM admissions WHERE discharge_date < admit_date") == 0
    # money sanity
    assert q("SELECT COUNT(*) FROM bills WHERE insurance_covered_inr > amount_inr") == 0
    # built-in pattern: ICU stays are the longest
    assert run_query(db, "SELECT ward_type FROM admissions WHERE discharge_date IS NOT NULL "
                         "GROUP BY 1 ORDER BY AVG(julianday(discharge_date) - "
                         "julianday(admit_date)) DESC LIMIT 1").rows[0][0] == "ICU"


def test_deterministic(tmp_path):
    a = build(tmp_path / "a.db", n_patients=50, n_appointments=100, n_admissions=30, n_lab_tests=40)
    b = build(tmp_path / "b.db", n_patients=50, n_appointments=100, n_admissions=30, n_lab_tests=40)
    sql = "SELECT SUM(amount_inr) FROM bills"
    assert run_query(a, sql).rows == run_query(b, sql).rows
