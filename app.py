from datetime import datetime, timedelta
import json
import math
import os
import re
import urllib.request
import pandas as pd
import streamlit as st

st.set_page_config(
    page_title="VEX Instructor Dispatcher", layout="wide"
)
st.title("🤖 ระบบจัดคิวครูสอน VEX Robotics")
# พิกัดจุดเริ่มต้นของบริษัท (อาคารเดอะธารา / ปัญญธารา แจ้งวัฒนะ)
OFFICE_LAT, OFFICE_LON = 13.90155, 100.53134


# --- ฟังก์ชันคำนวณระยะทาง (OSRM API + Fallback x1.5) ---
def parse_lat_lon(coord_str):
    """ดึงค่า Lat, Long จากข้อความตัวเลขหรือลิงก์ Google Maps"""
    if pd.isna(coord_str) or not str(coord_str).strip():
        return None, None
    s = str(coord_str).strip()
    match_at = re.search(r"@(-?\d+\.\d+),(-?\d+\.\d+)", s)
    if match_at:
        return float(match_at.group(1)), float(match_at.group(2))
    match_3d = re.search(r"!3d(-?\d+\.\d+)!4d(-?\d+\.\d+)", s)
    if match_3d:
        return float(match_3d.group(1)), float(match_3d.group(2))
    match_num = re.search(r"(-?\d+\.\d+)\s*,\s*(-?\d+\.\d+)", s)
    if match_num:
        return float(match_num.group(1)), float(match_num.group(2))
    return None, None


@st.cache_data(show_spinner=False)
def calc_road_distance_km(lat1, lon1, lat2, lon2):
    """ดึงระยะทางขับรถตามถนนจริง (กม.) ผ่าน OSRM หากไม่มีเน็ตจะคำนวณประมาณการ x1.5"""
    if None in (lat1, lon1, lat2, lon2):
        return None, ""
    try:
        url = f"http://router.project-osrm.org/route/v1/driving/{lon1},{lat1};{lon2},{lat2}?overview=false"
        req = urllib.request.urlopen(url, timeout=3)
        data = json.loads(req.read().decode("utf-8"))
        if data.get("code") == "Ok":
            meters = data["routes"][0]["distance"]
            mins = round(data["routes"][0]["duration"] / 60)
            return round(meters / 1000.0, 1), f"OSRM ถนนจริง (~{mins} นาที)"
    except Exception:
        pass

    # Fallback กรณีออฟไลน์
    R = 6371.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = (
        math.sin(dphi / 2) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    )
    straight_km = 2 * R * math.atan2(math.sqrt(a), math.sqrt(1 - a))
    return round(straight_km * 1.5, 1), "ประมาณการ x1.5"


# --- ฟังก์ชันทำความสะอาดและอ่านไฟล์ ---
def read_uploaded_file(file, skiprows=0, header="infer"):
    if file.name.endswith(".csv"):
        try:
            return pd.read_csv(
                file, skiprows=skiprows, header=header, encoding="utf-8"
            )
        except UnicodeDecodeError:
            file.seek(0)
            return pd.read_csv(
                file, skiprows=skiprows, header=header, encoding="cp874"
            )
    else:
        return pd.read_excel(file, skiprows=skiprows, header=header)


def extract_nickname(name_str):
    if pd.isna(name_str):
        return ""
    match = re.search(r"\((.*?)\)", str(name_str))
    if match:
        return match.group(1).strip().lower()
    return str(name_str).strip().lower()


def parse_timetable(file):
    df = read_uploaded_file(file, header=None)
    month_map = {}
    current_month = None
    for col_idx in range(7, df.shape[1]):
        m_val = df.iloc[0, col_idx]
        if pd.notna(m_val):
            current_month = str(m_val).strip()
        day_val = df.iloc[2, col_idx]
        if current_month and pd.notna(day_val):
            try:
                date_str = f"{int(float(day_val))}-{current_month}"
                dt = datetime.strptime(date_str, "%d-%b-%y").strftime("%Y-%m-%d")
                month_map[col_idx] = dt
            except Exception:
                pass
    schedule = {}
    for row_idx in range(7, df.shape[0]):
        staff_name = df.iloc[row_idx, 1]
        if pd.isna(staff_name):
            continue
        nick = extract_nickname(staff_name)
        schedule[nick] = {}
        for col_idx, dt_str in month_map.items():
            status = df.iloc[row_idx, col_idx]
            schedule[nick][dt_str] = (
                "" if pd.isna(status) else str(status).strip().replace("\n", " ")
            )
    return schedule


def parse_matrix(file):
    df = read_uploaded_file(file, skiprows=3)
    df.columns = [str(c).strip() for c in df.columns]
    df = df[df["ชื่อครู"].notna()].copy()
    df["nick"] = df["ชื่อครู"].apply(extract_nickname)
    skill_cols = [
        "VEX 123",
        "VEX GO",
        "VEX AIM",
        "VEX IQ",
        "VEX V5",
        "TTT AIM",
        "TTT GO",
        "TTT IQ",
        "TTT V5",
        "Comp. IQ",
        "Comp. V5",
    ]
    valid_marks = {"✓", "✔", "√", "1", "1.0", "true", "yes", "y", "x", "/"}
    for col in skill_cols:
        if col in df.columns:
            df[col] = df[col].apply(
                lambda x: str(x).strip().lower() in valid_marks
                if pd.notna(x)
                else False
            )
    return df


def parse_participants_info(raw_part):
    """แยกตัวเลขและหน่วย (คน หรือ Team) จากคอลัมน์จำนวนผู้เข้าร่วม"""
    if pd.isna(raw_part) or not str(raw_part).strip():
        return "ไม่ระบุ", 0, "คน"
    s = str(raw_part).strip()
    m_range = re.search(r"(\d+)\s*-\s*(\d+)", s)
    if m_range and "ป." not in s[: m_range.start() + 4]:
        num = int(m_range.group(2))
    else:
        nums = [
            int(n)
            for n in re.findall(r"\d+", s)
            if n not in ("4", "6", "12", "16", "69")
            or len(re.findall(r"\d+", s)) == 1
        ]
        num = max(nums) if nums else 0
    unit = "ทีม (Team)" if "team" in s.lower() else "คน"
    return s, num, unit


def parse_single_date(raw_date):
    """แปลงวันที่จากข้อความในไฟล์ Events เป็น datetime (แก้บั๊กปี 4 หลักบวก 1957 ซ้ำแล้ว)"""
    s = str(raw_date).strip()
    m_eng = re.search(r"(\d{1,2})[-/]([A-Za-z]+)[-/](\d{2,4})", s)
    m_num = re.search(r"(\d{1,2})[-/](\d{1,2})[-/](\d{2,4})", s)

    if m_eng:
        try:
            d, mon, y = m_eng.group(1), m_eng.group(2), m_eng.group(3)
            if len(y) == 2:
                y_int = int(y)
                y = str(y_int + 1957) if y_int >= 60 else str(y_int + 2000)
            return datetime.strptime(f"{d}-{mon}-{y}", "%d-%b-%Y"), False
        except Exception:
            pass
    elif m_num:
        try:
            d, m, y = int(m_num.group(1)), int(m_num.group(2)), int(m_num.group(3))
            if y >= 2500:
                y -= 543
            elif 60 <= y < 100:
                y += 1957
            elif y < 60:
                y += 2000
            return datetime(y, m, d), False
        except Exception:
            pass
    return None, True


def find_tentative_columns(df_events):
    """หาคอลัมน์ท้ายๆ ในไฟล์ Events ที่เก็บชื่อผู้สอน / Need (ตุ๊กตาที่เล็งไว้)"""
    keywords = ["ผู้สอน", "ครู", "need", "staff", "instructor", "ตุ๊กตา", "อาจารย์"]
    matched = [
        c for c in df_events.columns
        if any(k in str(c).lower() for k in keywords)
    ]
    if matched:
        return matched
    return list(df_events.columns[-3:])


def build_tentative_dict(df_events, known_nicks):
    """สร้าง dict เก็บรายชื่อตุ๊กตาที่เล็งไว้ในไฟล์ Events: {nick: {YYYY-MM-DD: [ชื่องาน, ...]}}"""
    tentative = {}
    if df_events is None or df_events.empty:
        return tentative

    target_cols = find_tentative_columns(df_events)
    for _, row in df_events.iterrows():
        dt, is_tbc = parse_single_date(row.get("วันที่", ""))
        if is_tbc or dt is None:
            continue
        dt_str = dt.strftime("%Y-%m-%d")
        sch_name = str(row.get("โรงเรียน", "ไม่ระบุงาน")).strip()

        raw_text = " ".join(
            str(row.get(c, "")) for c in target_cols if pd.notna(row.get(c))
        ).lower()
        if not raw_text.strip():
            continue

        for nick in known_nicks:
            if not nick:
                continue
            if re.search(rf"(?<![a-z]){re.escape(nick)}(?![a-z])", raw_text):
                tentative.setdefault(nick, {}).setdefault(dt_str, [])
                if sch_name not in tentative[nick][dt_str]:
                    tentative[nick][dt_str].append(sch_name)
    return tentative


def detect_event_defaults(ev_row):
    """วิเคราะห์ประเภทงาน รุ่น VEX วันที่ ภาษา อุปกรณ์ สถานะ TBC และรูปแบบ Online"""
    sch_str = str(ev_row.get("โรงเรียน", "")).lower()
    act_str = str(ev_row.get("กิจกรรม", "")).lower()
    rob_str = str(ev_row.get("หุ่นยนต์ที่ต้องการ", "")).upper()
    part_str = str(ev_row.get("จำนวนผู้เข้าร่วม", "")).lower()
    lang_col = str(ev_row.get("ภาษา ไทย/อังกฤษ", "")).lower()
    mkt_col = str(ev_row.get("อุปกรณ์ MKT", "") or "")
    equip_col = str(ev_row.get("อุปกรณ์ที่ทางโรงเรียนจัดหาให้", "")).lower()
    mode_col = str(ev_row.get("รูปแบบการอบรม", "")).lower()
    loc_col = str(ev_row.get("สถาน์ที่จัด", "")).lower()
    note_col = str(ev_row.get("หมายเหตุอื่นๆ", "")).lower()

    # 1. ประเภทงาน
    if any(k in act_str for k in ["อบรม", "ttt", "train the trainer", "ครู"]):
        job_type = "Train the Trainer (TTT)"
    elif any(k in act_str for k in ["แข่ง", "comp", "championship", "tournament"]):
        job_type = "แข่งขัน (Comp.)"
    else:
        job_type = "สอนนักเรียน (Teaching)"

    # 2. รุ่น VEX
    models = [m for m in ["123", "GO", "AIM", "IQ", "V5"] if m in rob_str]
    if not models:
        models = ["IQ"]

    if job_type == "สอนนักเรียน (Teaching)":
        skills = [f"VEX {m}" for m in models]
    elif job_type == "Train the Trainer (TTT)":
        skills = [f"TTT {m}" for m in models if m in ["AIM", "GO", "IQ", "V5"]] or [
            "TTT IQ"
        ]
    else:
        skills = [f"Comp. {m}" for m in models if m in ["IQ", "V5"]] or ["Comp. IQ"]

    # 3. วันที่
    parsed_dt, is_tbc = parse_single_date(ev_row.get("วันที่", ""))
    ev_date = parsed_dt if parsed_dt is not None else datetime.now() + timedelta(days=1)

    # 4. ภาษา
    combined_lang = f"{part_str} {lang_col}"
    if any(k in combined_lang for k in ["อังกฤษ", "eng", "ต่างชาติ"]):
        eng_default = "Intermediate ขึ้นไป"
    else:
        eng_default = "ไม่จำกัด (ไทยได้)"

    # 5. การเตรียมหุ่นยนต์ (อ่านทั้งคอลัมน์ อุปกรณ์ MKT และ อุปกรณ์ที่ทางโรงเรียนจัดหาให้)
    combined_equip = f"{mkt_col} {equip_col}".lower()
    if any(
        k in combined_equip
        for k in [
            "เตรียมอุปกรณ์",
            "ต้องเตรียม",
            "เตรียมไป",
            "ทางเราจัดหา",
            "ไม่มี",
            "บริษัท",
            "all robotics",
        ]
    ):
        equip_idx = 1
    else:
        equip_idx = 0

    m_set = re.search(r"(\d+)\s*(?:set|ชุด|กล่อง)", combined_equip, flags=re.IGNORECASE)
    equip_qty = int(m_set.group(1)) if m_set else 0

    # 6. ตรวจจับรูปแบบ Online
    online_text = f"{mode_col} {loc_col} {act_str} {note_col}"
    is_online = any(
        k in online_text
        for k in ["online", "ออนไลน์", "zoom", "google meet", "ms teams"]
    )

    # 7. ตรวจจับงานสอนประจำทุกวันศุกร์
    raw_date = str(ev_row.get("วันที่", "")).strip()
    combined_text = f"{sch_str} {act_str} {raw_date.lower()} {note_col}"
    if (
        "ตรังร่วมพัฒนา" in combined_text
        or "ทุกวันศุกร์" in combined_text
        or "วันศุกร์" in combined_text
    ):
        is_tbc = True
        default_weekdays = ["ศุกร์"]
        default_lookahead = 60
    else:
        default_weekdays = ["จันทร์", "อังคาร", "พุธ", "พฤหัสบดี", "ศุกร์"]
        default_lookahead = 14

    return (
        job_type,
        skills,
        ev_date,
        eng_default,
        equip_idx,
        equip_qty,
        is_tbc,
        default_weekdays,
        default_lookahead,
        is_online,
    )


def lookup_school_coord(sch_name, fallback_loc, schools_dict):
    clean_name = sch_name.strip()
    if clean_name in schools_dict and schools_dict[clean_name]:
        return schools_dict[clean_name]
    for db_name, coord in schools_dict.items():
        if coord and (clean_name in db_name or db_name in clean_name):
            return coord
    if "สารสาสน์ร่มเกล้า" in clean_name and "สารสาสน์วิเทศร่มเกล้า" in schools_dict:
        return schools_dict["สารสาสน์วิเทศร่มเกล้า"]
    if "สารสาสน์หนองแขม" in clean_name and "สารสาสน์วิเทศหนองแขม" in schools_dict:
        return schools_dict["สารสาสน์วิเทศหนองแขม"]
    return fallback_loc


# --- Sidebar: ลากวางไฟล์พร้อมกันทีเดียว + โหลดอัตโนมัติจากโฟลเดอร์ ---
st.sidebar.header("📂 อัปโหลดไฟล์ข้อมูล")
uploaded_files = st.sidebar.file_uploader(
    "ลากไฟล์ทั้ง 4 ไฟล์ (หรือเฉพาะไฟล์ที่อัปเดต) มาวางพร้อมกันที่นี่ได้เลย",
    type=["csv", "xlsx"],
    accept_multiple_files=True,
)

f_matrix = f_timetable = f_events = f_schools = None

for f in uploaded_files:
    fname = f.name.lower()
    if "matrix" in fname or "skill" in fname or "availability" in fname:
        f_matrix = f
    elif "timetable" in fname or "staff" in fname:
        f_timetable = f
    elif "event" in fname or "กำหนดการ" in fname:
        f_events = f
    elif "school" in fname or "พิกัด" in fname:
        f_schools = f

for fname in os.listdir("."):
    if fname.startswith("~$") or not fname.endswith((".csv", ".xlsx")):
        continue
    low = fname.lower()
    if not f_matrix and ("matrix" in low or "availability" in low):
        f_matrix = open(fname, "rb")
    elif not f_timetable and ("timetable" in low or "staff" in low):
        f_timetable = open(fname, "rb")
    elif not f_events and ("event" in low or "กำหนดการ" in low):
        f_events = open(fname, "rb")
    elif not f_schools and ("school" in low or "พิกัด" in low):
        f_schools = open(fname, "rb")

st.sidebar.markdown("**สถานะไฟล์ในระบบ:**")
st.sidebar.write(
    f"{'✅' if f_matrix else '❌'} Teacher Skill Matrix"
    f"{' (' + os.path.basename(f_matrix.name) + ')' if f_matrix else ''}"
)
st.sidebar.write(
    f"{'✅' if f_timetable else '❌'} Timetable Staff"
    f"{' (' + os.path.basename(f_timetable.name) + ')' if f_timetable else ''}"
)
st.sidebar.write(
    f"{'✅' if f_events else '⚠️'} Events 2026"
    f"{' (' + os.path.basename(f_events.name) + ')' if f_events else ' (เสริม)'}"
)
st.sidebar.write(
    f"{'✅' if f_schools else '⚠️'} Schools DB"
    f"{' (' + os.path.basename(f_schools.name) + ')' if f_schools else ' (เสริม)'}"
)

# ตัวเลือกจัดการรายชื่อตุ๊กตาจากไฟล์ Events
st.sidebar.markdown("---")
st.sidebar.subheader("⚙️ ตั้งค่าคิวตุ๊กตา (Events)")
lock_tentative = st.sidebar.checkbox(
    "ล็อกรายชื่อตุ๊กตาในไฟล์ Events เป็น 'ไม่ว่าง'",
    value=False,
    help="ถ้าไม่ติ๊ก: รายชื่อในช่องผู้สอน/Need ของไฟล์ Events จะยังคงนับว่า 'ว่าง' และขึ้นป้าย 🟡 เล็งไว้ เพื่อเอาไว้พิจารณาในที่ประชุม",
)

if f_matrix and f_timetable:
    df_skills = parse_matrix(f_matrix)
    schedule_dict = parse_timetable(f_timetable)
    known_nicks = list(df_skills["nick"].dropna().unique())

    schools_dict = {}
    if f_schools:
        df_sch = read_uploaded_file(f_schools)
        for _, r in df_sch.iterrows():
            if pd.notna(r.iloc[0]) and pd.notna(r.iloc[1]):
                schools_dict[str(r.iloc[0]).strip()] = str(r.iloc[1]).strip()

    df_events = None
    tentative_dict = {}
    if f_events:
        df_events = read_uploaded_file(f_events)
        df_events = df_events[df_events["โรงเรียน"].notna()].copy()
        tentative_dict = build_tentative_dict(df_events, known_nicks)

    # --- ส่วนที่ 1: เลือก Event หรือกำหนดเงื่อนไขวิชาการ ---
    st.subheader("1️⃣ ข้อมูลงานและคุณสมบัติผู้สอน")
    default_coord = ""
    default_job_type = "สอนนักเรียน (Teaching)"
    default_skills = ["VEX IQ"]
    default_date = datetime.now() + timedelta(days=1)
    default_eng = "ไม่จำกัด (ไทยได้)"
    default_part_text = ""
    default_part_num = 0
    default_part_unit = "คน"
    default_equip_idx = 0
    default_equip_qty = 0
    is_tbc_event = False
    default_weekdays = ["จันทร์", "อังคาร", "พุธ", "พฤหัสบดี", "ศุกร์"]
    default_lookahead = 14
    default_is_online = False
    ev_key = "manual"

    if df_events is not None:
        event_options = ["--- กำหนดเงื่อนไขเอง ---"] + [
            f"No.{row['No.']} | {row['วันที่'] if pd.notna(row['วันที่']) else 'ยังไม่ระบุวัน'} | {row['โรงเรียน']}"
            f" ({row['หุ่นยนต์ที่ต้องการ']})"
            for _, row in df_events.iterrows()
        ]
        chosen_ev = st.selectbox(
            "เลือกงานจากตาราง Events (เพื่อดึงข้อมูลสถานที่/ผู้เข้าร่วม/อุปกรณ์):",
            event_options,
        )
        if chosen_ev != "--- กำหนดเงื่อนไขเอง ---":
            ev_idx = event_options.index(chosen_ev) - 1
            ev_row = df_events.iloc[ev_idx]
            ev_key = f"ev_{ev_idx}"
            loc_val = str(ev_row["สถาน์ที่จัด"]) if pd.notna(ev_row["สถาน์ที่จัด"]) else ""
            sch_name = str(ev_row["โรงเรียน"]).strip()
            default_coord = lookup_school_coord(sch_name, loc_val, schools_dict)
            (
                default_job_type,
                default_skills,
                default_date,
                default_eng,
                default_equip_idx,
                default_equip_qty,
                is_tbc_event,
                default_weekdays,
                default_lookahead,
                default_is_online,
            ) = detect_event_defaults(ev_row)
            default_part_text, default_part_num, default_part_unit = (
                parse_participants_info(ev_row.get("จำนวนผู้เข้าร่วม"))
            )

            equip_school_note = (
                str(ev_row.get("อุปกรณ์ที่ทางโรงเรียนจัดหาให้", "-"))
                if pd.notna(ev_row.get("อุปกรณ์ที่ทางโรงเรียนจัดหาให้"))
                else "-"
            )
            mode_note = (
                str(ev_row.get("รูปแบบการอบรม", "-"))
                if pd.notna(ev_row.get("รูปแบบการอบรม"))
                else "-"
            )

            # 1. แสดงกล่องข้อมูลงานปกติ
            st.info(
                f"**กิจกรรม:** {ev_row['กิจกรรม']} | **เวลา:** {ev_row['เวลา']} |"
                f" **รูปแบบ:** {mode_note} | **หุ่นที่ระบุ:** {ev_row['หุ่นยนต์ที่ต้องการ']}\n\n👥"
                f" **ผู้เข้าร่วม:** {default_part_text} | 🏫 **อุปกรณ์ที่ รร. มี:**"
                f" {equip_school_note}"
            )

            # 2. แยก "ตุ๊กตาที่เล็งไว้" ออกมาเป็นกล่องการ์ดเด่นๆ โดยเฉพาะ
            tent_cols = find_tentative_columns(df_events)
            tent_items = [
                (str(c).strip(), str(ev_row[c]).strip())
                for c in tent_cols
                if c in ev_row and pd.notna(ev_row[c]) and str(ev_row[c]).strip()
            ]
            if tent_items:
                badges_html = "".join(
                    f"""
                    <div style="
                        display: inline-block;
                        background-color: #3d2f0a;
                        border: 1.5px solid #f59e0b;
                        color: #fde68a;
                        padding: 6px 14px;
                        border-radius: 999px;
                        margin: 4px 8px 4px 0;
                        font-size: 0.95rem;
                        font-weight: 600;
                    ">
                        👤 {col_name}: <span style="color: #ffffff;">{val}</span>
                    </div>
                    """
                    for col_name, val in tent_items
                )
                st.markdown(
                    f"""
                    <div style="
                        background: linear-gradient(90deg, rgba(245,158,11,0.18), rgba(245,158,11,0.06));
                        border-left: 6px solid #f59e0b;
                        border-radius: 8px;
                        padding: 12px 18px;
                        margin: 10px 0 14px 0;
                    ">
                        <div style="
                            color: #fbbf24;
                            font-size: 1.05rem;
                            font-weight: 700;
                            margin-bottom: 6px;
                        ">
                            🎯 ตุ๊กตาที่เล็งไว้ในไฟล์ Events (ยังไม่เคาะสรุป)
                        </div>
                        {badges_html}
                    </div>
                    """,
                    unsafe_allow_html=True,
                )

            if is_tbc_event:
                st.warning(
                    "⏳ **งานนี้ยังไม่ได้ระบุวันแน่นอน (TBC / สอนต่อเนื่องรายสัปดาห์):**"
                    " ระบบเปิดโหมดหาวันว่างล่วงหน้าให้อัตโนมัติ สามารถเลือกช่วงวัน (14–90 วัน)"
                    " และระบุวันในสัปดาห์ (เช่น เฉพาะวันศุกร์) ที่ด้านล่างได้เลยครับ"
                )

    job_types_list = [
        "สอนนักเรียน (Teaching)",
        "Train the Trainer (TTT)",
        "แข่งขัน (Comp.)",
    ]
    eng_list = [
        "ไม่จำกัด (ไทยได้)",
        "Intermediate ขึ้นไป",
        "Advanced / Fluent เท่านั้น",
    ]

    c1, c2, c3, c4, c5 = st.columns([1.2, 1.3, 1.3, 1.2, 1.0])
    with c1:
        # ดักไว้กรณีปีเพี้ยนเกินจริง
        if default_date.year > 2100:
            default_date = default_date.replace(year=2027)
        target_date = st.date_input(
            "วันที่จัดงาน (วันเริ่ม)",
            value=default_date,
            key=f"date_{ev_key}",
        )
        num_days = st.number_input(
            "จำนวนวันต่อเนื่อง (วัน)",
            min_value=1,
            max_value=14,
            value=1,
            key=f"days_{ev_key}",
        )
        target_dates = [
            target_date + timedelta(days=i) for i in range(int(num_days))
        ]
        target_date_strs = [d.strftime("%Y-%m-%d") for d in target_dates]
        target_date_str = target_date_strs[0]
    with c2:
        job_type = st.selectbox(
            "ประเภทงาน",
            job_types_list,
            index=job_types_list.index(default_job_type),
            key=f"jt_{ev_key}",
        )
    with c3:
        if job_type == "สอนนักเรียน (Teaching)":
            opts = ["VEX 123", "VEX GO", "VEX AIM", "VEX IQ", "VEX V5"]
            def_val = (
                [s for s in default_skills if s in opts]
                if job_type == default_job_type
                else ["VEX IQ"]
            )
            req_skills = st.multiselect(
                "รุ่น VEX ที่ต้องการ", opts, default=def_val, key=f"sk_teach_{ev_key}"
            )
        elif job_type == "Train the Trainer (TTT)":
            opts = ["TTT AIM", "TTT GO", "TTT IQ", "TTT V5"]
            def_val = (
                [s for s in default_skills if s in opts]
                if job_type == default_job_type
                else ["TTT IQ"]
            )
            req_skills = st.multiselect(
                "หลักสูตร TTT", opts, default=def_val, key=f"sk_ttt_{ev_key}"
            )
        else:
            opts = ["Comp. IQ", "Comp. V5"]
            def_val = (
                [s for s in default_skills if s in opts]
                if job_type == default_job_type
                else ["Comp. IQ"]
            )
            req_skills = st.multiselect(
                "รุ่นแข่งขัน", opts, default=def_val, key=f"sk_comp_{ev_key}"
            )
    with c4:
        eng_req = st.selectbox(
            "ระดับภาษาอังกฤษ",
            eng_list,
            index=eng_list.index(default_eng),
            key=f"eng_{ev_key}",
        )
    with c5:
        part_count = st.number_input(
            f"จำนวนผู้เข้าร่วม ({default_part_unit})",
            min_value=0,
            max_value=5000,
            value=default_part_num,
            key=f"part_{ev_key}",
        )

    # --- คำนวณคำแนะนำจำนวนครูและชุดหุ่นยนต์จากจำนวนผู้เข้าร่วม ---
    if part_count > 0:
        if default_part_unit == "ทีม (Team)":
            rec_teachers = max(1, math.ceil(part_count / 5))
            rec_kits = part_count
            st.caption(
                f"💡 **ประเมินกำลังพลจาก {part_count} ทีม:** ควรใช้ครูผู้สอน/กรรมการประมาณ"
                f" **{rec_teachers} คน** (1 คนดูแล ~5 ทีม) และหากต้องเตรียมหุ่นไปเองควรใช้"
                f" **{rec_kits} ชุด**"
            )
        else:
            rec_teachers = max(1, math.ceil(part_count / 15))
            rec_kits = max(1, math.ceil(part_count / 2))
            st.caption(
                f"💡 **ประเมินกำลังพลจาก {part_count} คน:** ควรใช้ครูผู้สอนประมาณ"
                f" **{rec_teachers} คน** (1 คนต่อ ~15 คน) และหากต้องเตรียมหุ่นไปเองควรใช้"
                f" **{rec_kits} ชุด** (จับคู่ 2 คน/ชุด)"
            )
    else:
        rec_kits = 4

    # --- ส่วนที่ 2: เงื่อนไขสถานที่ การเดินทาง และอุปกรณ์ ---
    st.subheader("2️⃣ สถานที่ การเดินทาง และอุปกรณ์")

    is_online = st.checkbox(
        "💻 สอนออนไลน์ (Online) — ไม่ต้องเดินทางไปสถานที่",
        value=default_is_online,
        key=f"online_{ev_key}",
    )

    sch_lat, sch_lon = None, None
    transport_mode = "ออนไลน์ (ไม่ต้องเดินทาง)"
    require_car = False
    equip_mode = "โรงเรียนมีแล้ว (ไม่ต้องเตรียมไป)"
    kit_count = 0
    has_field = False

    if is_online:
        st.success(
            "🌐 **โหมดสอนออนไลน์ (Online):** ตัดเงื่อนไขระยะทาง การเดินทาง และขนส่งอุปกรณ์ออกเรียบร้อยแล้วครับ"
        )
    else:
        l1, l2, l3 = st.columns([2, 1.5, 1.5])
        with l1:
            school_coord_input = st.text_input(
                "📍 พิกัดโรงเรียน (วางตัวเลข Lat, Long หรือลิงก์ Google Maps เต็ม)",
                value=default_coord,
                key=f"coord_{ev_key}",
                placeholder="เช่น 13.7563, 100.5018 หรือวางลิงก์จาก Google Maps",
            )
            sch_lat, sch_lon = parse_lat_lon(school_coord_input)
            if school_coord_input and sch_lat is None:
                st.caption(
                    "⚠️ ลิงก์ย่อ (maps.app.goo.gl) ดึงพิกัดตรงๆ ไม่ได้"
                    " กรุณาเปิดในเบราว์เซอร์แล้วก๊อปปี้ตัวเลข `Lat, Long` มาวางครับ"
                )
            elif sch_lat is not None:
                office_dist, dist_src = calc_road_distance_km(
                    OFFICE_LAT, OFFICE_LON, sch_lat, sch_lon
                )
                st.caption(
                    f"✅ อ่านพิกัดสำเร็จ ({sch_lat:.4f}, {sch_lon:.4f}) —"
                    f" ห่างจากออฟฟิศแจ้งวัฒนะ **{office_dist} กม.** ({dist_src})"
                )

        with l2:
            transport_mode = st.radio(
                "🚐 การเดินทางไปโรงเรียน",
                ["มีรถตู้บริษัท (รับ-ส่ง)", "ครูเดินทางเอง (ไปตรง/เบิกค่าเดินทาง)"],
                index=1,
            )
            if transport_mode == "ครูเดินทางเอง (ไปตรง/เบิกค่าเดินทาง)":
                require_car = st.checkbox("คัดเฉพาะครูที่มีรถยนต์ส่วนตัว", value=False)

        with l3:
            equip_mode = st.radio(
                "📦 การเตรียมหุ่นยนต์",
                ["โรงเรียนมีแล้ว (ไม่ต้องเตรียมไป)", "ครูต้องเตรียมหุ่นยนต์ไปเอง"],
                index=default_equip_idx,
                key=f"eq_{ev_key}",
            )
            if equip_mode == "ครูต้องเตรียมหุ่นยนต์ไปเอง":
                init_kits = default_equip_qty if default_equip_qty > 0 else rec_kits
                kit_count = st.number_input(
                    "จำนวนชุดหุ่นยนต์ (กล่อง/ชุด)",
                    min_value=1,
                    max_value=50,
                    value=min(50, init_kits),
                    key=f"kits_{ev_key}",
                )
                has_field = st.checkbox(
                    "มีสนามแข่ง / อุปกรณ์เสริมชิ้นใหญ่ด้วย", value=False
                )

        if (
            equip_mode == "ครูต้องเตรียมหุ่นยนต์ไปเอง"
            and transport_mode == "ครูเดินทางเอง (ไปตรง/เบิกค่าเดินทาง)"
        ):
            if kit_count >= 4 or has_field:
                st.warning(
                    f"🚚 **ข้อควรระวัง:** ต้องขนหุ่นยนต์ {kit_count} ชุด"
                    f" {'+ สนาม ' if has_field else ''}แต่ไม่มีรถตู้บริษัท"
                    " แนะนำเลือกครูที่มีรถยนต์ส่วนตัว หรือเรียกรถขนส่ง (Lalamove/Grab)"
                    " ช่วยขนอุปกรณ์ครับ"
                )

    # --- ตัวเลือกโหมดค้นหาวันว่าง (ระบุวันในสัปดาห์ + ระยะเวลาล่วงหน้า) ---
    st.markdown("---")
    tbc_mode = st.checkbox(
        "📅 โหมดหาวันว่างล่วงหน้า (สำหรับงานยังไม่ลงวัน / งานสอนประจำรายสัปดาห์)",
        value=is_tbc_event,
        key=f"tbc_{ev_key}",
    )

    weekday_names = [
        "จันทร์",
        "อังคาร",
        "พุธ",
        "พฤหัสบดี",
        "ศุกร์",
        "เสาร์",
        "อาทิตย์",
    ]
    lookahead_options = {
        "14 วัน (2 สัปดาห์)": 14,
        "30 วัน (1 เดือน)": 30,
        "60 วัน (2 เดือน)": 60,
        "90 วัน (3 เดือน)": 90,
    }

    if not tbc_mode:
        only_available = st.checkbox(
            f"แสดงเฉพาะครูที่ 'ว่างครบทั้ง {int(num_days)} วัน' ใน Timetable",
            value=True,
        )
        selected_weekdays = weekday_names[:5]
        lookahead_days = 14
    else:
        only_available = False
        tc1, tc2 = st.columns([1.2, 2.5])
        with tc1:
            default_la_label = next(
                (k for k, v in lookahead_options.items() if v == default_lookahead),
                "14 วัน (2 สัปดาห์)",
            )
            la_choice = st.selectbox(
                "ระยะเวลาที่ต้องการดูล่วงหน้า",
                list(lookahead_options.keys()),
                index=list(lookahead_options.keys()).index(default_la_label),
                key=f"la_{ev_key}",
            )
            lookahead_days = lookahead_options[la_choice]
        with tc2:
            selected_weekdays = st.multiselect(
                "เลือกเฉพาะวันในสัปดาห์ที่ต้องการเช็กคิวว่าง (เช่น เฉพาะวันศุกร์):",
                weekday_names,
                default=default_weekdays,
                key=f"wd_{ev_key}",
            )

    selected_wd_indices = {weekday_names.index(w) for w in selected_weekdays}

    # --- ประมวลผลและจัดอันดับ ---
    results = []
    free_statuses = {"", "38", "ARB", "Set Up", "Set up", "ยังไม่ลงตาราง"}

    for _, row in df_skills.iterrows():
        nick = row["nick"]
        if not all(row.get(s, False) for s in req_skills):
            continue

        eng_level = str(row.get("ระดับภาษาอังกฤษ", "")).strip()
        if eng_req == "Intermediate ขึ้นไป" and eng_level not in [
            "Intermediate",
            "Advanced / Fluent",
        ]:
            continue
        if eng_req == "Advanced / Fluent เท่านั้น" and eng_level != "Advanced / Fluent":
            continue

        has_car_val = str(row.get("มีรถยนต์ส่วนตัว", "")).strip()
        has_car = has_car_val in ["✓", "มี", "Yes", "TRUE", "True"]
        if not is_online and require_car and not has_car:
            continue

        # ตรวจสอบคิวว่างครบทุกวันที่ระบุ
        free_cnt = 0
        busy_details = []
        tent_details = []

        for dt_obj, dt_str in zip(target_dates, target_date_strs):
            d_label = dt_obj.strftime("%d/%m")
            d_status = schedule_dict.get(nick, {}).get(dt_str, "ยังไม่ลงตาราง")
            t_events = tentative_dict.get(nick, {}).get(dt_str, [])
            is_day_free_tt = d_status in free_statuses

            if is_day_free_tt and not (lock_tentative and t_events):
                free_cnt += 1
                if t_events:
                    tent_details.append(f"{d_label}({', '.join(t_events)})")
            else:
                if not is_day_free_tt:
                    busy_details.append(f"{d_label}:{d_status}")
                else:
                    busy_details.append(f"{d_label}:ตุ๊กตา({', '.join(t_events)})")

        is_free = free_cnt == len(target_date_strs)

        if not tbc_mode and only_available and not is_free:
            continue

        # สร้างข้อความสถานะวันงานให้แยกชัดเจนระหว่าง คิวจริง vs ตุ๊กตา
        if len(target_date_strs) == 1:
            d_status = schedule_dict.get(nick, {}).get(target_date_str, "ยังไม่ลงตาราง")
            t_events = tentative_dict.get(nick, {}).get(target_date_str, [])
            if is_free:
                if t_events:
                    status_display = f"🟡 ว่าง (เล็งไว้: {', '.join(t_events)})"
                else:
                    status_display = f"✅ ว่าง ({d_status if d_status else 'ไม่มีคิว'})"
            else:
                status_display = f"❌ ติด: {busy_details[0]}"
        else:
            if is_free:
                if tent_details:
                    status_display = (
                        f"🟡 ว่างครบ {free_cnt}/{len(target_date_strs)} วัน"
                        f" (เล็งไว้: {', '.join(tent_details)})"
                    )
                else:
                    status_display = f"✅ ว่างครบ {free_cnt}/{len(target_date_strs)} วัน"
            else:
                status_display = (
                    f"⚠️ ว่าง {free_cnt}/{len(target_date_strs)} วัน"
                    f" (ติด: {', '.join(busy_details)})"
                )

        # คำนวณวันว่างล่วงหน้าตามจำนวนวันและวันในสัปดาห์ที่เลือก
        upcoming_free_days = []
        total_target_days = 0
        if tbc_mode and selected_wd_indices:
            for d_offset in range(lookahead_days):
                check_dt = target_date + timedelta(days=d_offset)
                if check_dt.weekday() not in selected_wd_indices:
                    continue
                total_target_days += 1
                check_str = check_dt.strftime("%Y-%m-%d")
                st_val = schedule_dict.get(nick, {}).get(check_str, "ยังไม่ลงตาราง")
                t_ev = tentative_dict.get(nick, {}).get(check_str, [])

                is_day_free = st_val in free_statuses and not (lock_tentative and t_ev)
                if is_day_free:
                    tag = "*" if t_ev else ""
                    if len(selected_wd_indices) > 1:
                        short_wd = ["จ.", "อ.", "พ.", "พฤ.", "ศ.", "ส.", "อา."][
                            check_dt.weekday()
                        ]
                        upcoming_free_days.append(f"{check_dt.strftime('%d/%m')}({short_wd}){tag}")
                    else:
                        upcoming_free_days.append(f"{check_dt.strftime('%d/%m')}{tag}")

        if not selected_wd_indices:
            free_days_summary = "⚠️ กรุณาเลือกวันในสัปดาห์"
        elif upcoming_free_days:
            free_days_summary = (
                f"ว่าง {len(upcoming_free_days)}/{total_target_days} วัน ➔ "
                + ", ".join(upcoming_free_days)
            )
        else:
            free_days_summary = f"❌ เต็มตลอด ({0}/{total_target_days} วัน)"

        if is_online:
            dist_km = 0.0
            dist_display = "💻 ออนไลน์"
            travel_note = "🌐 สอนออนไลน์ (ไม่ต้องเดินทาง)"
            equip_note = "💻 สอนผ่านระบบออนไลน์"
        else:
            home_coord_str = row.get("พิกัดที่พัก (Lat, Long)", "")
            home_lat, home_lon = parse_lat_lon(home_coord_str)
            dist_km, _ = calc_road_distance_km(home_lat, home_lon, sch_lat, sch_lon)
            dist_display = (
                f"{dist_km} กม." if dist_km is not None else "ยังไม่ระบุพิกัดบ้าน"
            )
            if transport_mode == "มีรถตู้บริษัท (รับ-ส่ง)":
                travel_note = "🚐 ไปรถตู้บริษัท"
            else:
                travel_note = (
                    "🚗 ขับรถส่วนตัว" if has_car else "🚆 เดินทางสาธารณะ/แท็กซี่"
                )
            if equip_mode == "ครูต้องเตรียมหุ่นยนต์ไปเอง":
                equip_note = (
                    f"📦 เตรียมหุ่น {kit_count} ชุด{' + สนาม' if has_field else ''}"
                )
            else:
                equip_note = "✅ ตัวเปล่า (รร. มีของ)"

        results.append({
            "ชื่อครู": row["ชื่อครู"],
            "สถานะวันงาน": status_display,
            "สรุปวันว่าง": free_days_summary,
            "จำนวนวันว่าง": len(upcoming_free_days),
            "ระยะทางจากบ้าน (กม.)": dist_km if dist_km is not None else 9999.0,
            "ระยะทางแสดงผล": dist_display,
            "รูปแบบเดินทาง": travel_note,
            "การเตรียมอุปกรณ์": equip_note,
            "ภาษาอังกฤษ": eng_level if eng_level != "nan" else "-",
            "ทักษะที่สอนได้": row["ความสามารถ (สรุป)"],
        })

    st.markdown("---")
    if tbc_mode:
        wd_label = (
            ", ".join(selected_weekdays) if selected_weekdays else "ยังไม่เลือกวัน"
        )
        st.subheader(
            f"📅 ผลการค้นหาวันว่างล่วงหน้า {lookahead_days} วัน (เฉพาะวัน: {wd_label}) —"
            f" พบครู {len(results)} คน"
        )
        st.caption("*(หมายเหตุ: วันที่มีเครื่องหมาย `*` คือวันที่มีชื่อเป็นตุ๊กตาเล็งไว้ในไฟล์ Events แต่ยังไม่คอนเฟิร์ม)*")
    else:
        date_range_label = (
            target_date_strs[0]
            if len(target_date_strs) == 1
            else f"{target_date_strs[0]} ถึง {target_date_strs[-1]} ({len(target_date_strs)} วัน)"
        )
        st.subheader(
            f"📋 ผลการคัดกรองและจัดอันดับ ({len(results)} คน) — วันที่ {date_range_label}"
        )

    if results:
        df_res = pd.DataFrame(results)
        if tbc_mode:
            df_res = df_res.sort_values(
                by=["จำนวนวันว่าง", "ระยะทางจากบ้าน (กม.)"], ascending=[False, True]
            )
            if is_online:
                display_cols = [
                    "ชื่อครู",
                    "สรุปวันว่าง",
                    "รูปแบบเดินทาง",
                    "ภาษาอังกฤษ",
                    "ทักษะที่สอนได้",
                ]
            else:
                display_cols = [
                    "ชื่อครู",
                    "สรุปวันว่าง",
                    "ระยะทางแสดงผล",
                    "รูปแบบเดินทาง",
                    "การเตรียมอุปกรณ์",
                    "ภาษาอังกฤษ",
                    "ทักษะที่สอนได้",
                ]
        else:
            if (
                not is_online
                and sch_lat is not None
                and transport_mode == "ครูเดินทางเอง (ไปตรง/เบิกค่าเดินทาง)"
            ):
                df_res = df_res.sort_values(by="ระยะทางจากบ้าน (กม.)", ascending=True)
            if is_online:
                display_cols = [
                    "ชื่อครู",
                    "สถานะวันงาน",
                    "รูปแบบเดินทาง",
                    "ภาษาอังกฤษ",
                    "ทักษะที่สอนได้",
                ]
            else:
                display_cols = [
                    "ชื่อครู",
                    "สถานะวันงาน",
                    "ระยะทางแสดงผล",
                    "รูปแบบเดินทาง",
                    "การเตรียมอุปกรณ์",
                    "ภาษาอังกฤษ",
                    "ทักษะที่สอนได้",
                ]
        st.dataframe(df_res[display_cols], use_container_width=True, hide_index=True)
    else:
        st.warning(
            "ไม่พบครูที่ตรงตามเงื่อนไขทั้งหมด"
            " ลองปรับลดเงื่อนไขหรือติ๊กแสดงคนติดภารกิจเพื่อดูคิวสลับงานครับ"
        )
else:
    st.info(
        "👈 กรุณาลากไฟล์ **Teacher Skill Matrix** และ **Timetable Staff 2026**"
        " มาวางที่แถบด้านซ้าย (หรือวางไว้ในโฟลเดอร์เดียวกับ `app.py`)"
    )