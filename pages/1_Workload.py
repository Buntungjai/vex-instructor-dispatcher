from datetime import datetime
import os
import re
import pandas as pd
import streamlit as st

st.set_page_config(
    page_title="VEX Instructor Workload Dashboard", layout="wide"
)
st.title("📊 ระบบสรุปภาระงานครูสอน VEX Robotics (Workload)")


# --- ฟังก์ชันอ่านไฟล์และแปลงข้อมูล ---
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


def parse_timetable_records(file):
    """แปลง Timetable เป็นรายการแบบตาราง (Long Format) เพื่อง่ายต่อการนับ Workload"""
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
                dt = datetime.strptime(date_str, "%d-%b-%y")
                month_map[col_idx] = (dt, dt.strftime("%Y-%m"), current_month)
            except Exception:
                pass

    records = []
    for row_idx in range(7, df.shape[0]):
        staff_name = df.iloc[row_idx, 1]
        if pd.isna(staff_name):
            continue
        staff_str = str(staff_name).strip()
        nick = extract_nickname(staff_str)
        for col_idx, (dt, ym, m_label) in month_map.items():
            status = df.iloc[row_idx, col_idx]
            st_val = (
                "" if pd.isna(status) else str(status).strip().replace("\n", " ")
            )
            records.append({
                "ชื่อครู": staff_str,
                "nick": nick,
                "วันที่": dt,
                "เดือน": ym,
                "ชื่อเดือน": m_label,
                "วันในสัปดาห์": dt.weekday(),  # 0=จันทร์, 5=เสาร์, 6=อาทิตย์
                "สถานะ": st_val,
            })
    return pd.DataFrame(records)


def classify_status(status_str):
    """จัดหมวดหมู่สถานะจาก Timetable เพื่อนับ Workload"""
    s = str(status_str).strip()
    low = s.lower()

    if s in {"", "38", "ARB", "Set Up", "Set up"}:
        return "ว่าง / งานออฟฟิศ"
    if any(k in low for k in ["ลา", "leave", "ป่วย", "พักร้อน", "sick", "al", "sl"]):
        return "วันลา"
    if any(k in low for k in ["หยุด", "off", "holiday"]):
        return "วันหยุด"
    if any(k in low for k in ["อบรม", "ttt", "train"]):
        return "งานอบรม (TTT)"
    if any(k in low for k in ["แข่ง", "comp", "judge", "ref", "event"]):
        return "งานแข่ง / Event"
    # ค่าอื่นๆ ที่ไม่ใช่ค่าว่าง/วันลา ถือเป็นวันออกสอนหรือปฏิบัติงานนอกสถานที่
    return "สอน / ออกงาน"


# --- Sidebar: อัปโหลดหรือโหลดไฟล์อัตโนมัติ ---
st.sidebar.header("📂 อัปโหลดไฟล์ Timetable")
uploaded_files = st.sidebar.file_uploader(
    "ลากไฟล์ Timetable Staff มาวางที่นี่ (หากไม่วางจะดึงจากโฟลเดอร์อัตโนมัติ)",
    type=["csv", "xlsx"],
    accept_multiple_files=False,
)

f_timetable = uploaded_files
if not f_timetable:
    for fname in os.listdir("."):
        if fname.startswith("~$") or not fname.endswith((".csv", ".xlsx")):
            continue
        low = fname.lower()
        if "timetable" in low or "staff" in low:
            f_timetable = open(fname, "rb")
            break

if f_timetable:
    st.sidebar.success(f"✅ โหลดไฟล์: {os.path.basename(f_timetable.name)}")
    df_rec = parse_timetable_records(f_timetable)

    if df_rec.empty:
        st.error("ไม่พบข้อมูลตารางเวลาในไฟล์ กรุณาตรวจสอบรูปแบบไฟล์ Timetable ครับ")
    else:
        df_rec["หมวดหมู่"] = df_rec["สถานะ"].apply(classify_status)
        df_rec["เป็นวันทำงานหลัก"] = df_rec["หมวดหมู่"].isin(
            ["สอน / ออกงาน", "งานอบรม (TTT)", "งานแข่ง / Event"]
        )
        df_rec["ติดเสาร์อาทิตย์"] = df_rec["เป็นวันทำงานหลัก"] & df_rec[
            "วันในสัปดาห์"
        ].isin([5, 6])

        # --- ตัวกรองเดือนและครู ---
        st.sidebar.markdown("---")
        st.sidebar.subheader("🔍 ตัวกรองข้อมูล")
        month_options = ["ทั้งหมด (ทั้งไฟล์)"] + sorted(df_rec["เดือน"].unique())
        selected_month = st.sidebar.selectbox("เลือกเดือนที่ต้องการดู", month_options)

        if selected_month != "ทั้งหมด (ทั้งไฟล์)":
            df_filtered = df_rec[df_rec["เดือน"] == selected_month].copy()
            period_label = f"เดือน {selected_month}"
        else:
            df_filtered = df_rec.copy()
            period_label = "รวมทุกเดือนในไฟล์"

        staff_list = sorted(df_filtered["ชื่อครู"].unique())
        selected_staff = st.sidebar.multiselect(
            "กรองเฉพาะครู (เว้นว่าง = ดูทุกคน)", staff_list, default=[]
        )
        if selected_staff:
            df_filtered = df_filtered[df_filtered["ชื่อครู"].isin(selected_staff)]

        # --- สรุปยอด Workload รายคน ---
        summary = (
            df_filtered.groupby("ชื่อครู")
            .agg(
                รวมวันออกงาน=("เป็นวันทำงานหลัก", "sum"),
                สอน_ออกงาน=("หมวดหมู่", lambda x: (x == "สอน / ออกงาน").sum()),
                อบรม_TTT=("หมวดหมู่", lambda x: (x == "งานอบรม (TTT)").sum()),
                งานแข่ง_Event=("หมวดหมู่", lambda x: (x == "งานแข่ง / Event").sum()),
                weekend_days=("ติดเสาร์อาทิตย์", "sum"),
                วันลา=("หมวดหมู่", lambda x: (x == "วันลา").sum()),
            )
            .reset_index()
            .sort_values(by="รวมวันออกงาน", ascending=False)
        )

        # --- KPI Metrics ด้านบน ---
        st.subheader(f"📌 ภาพรวมภาระงาน ({period_label})")
        m1, m2, m3, m4 = st.columns(4)
        total_jobs = int(summary["รวมวันออกงาน"].sum())
        avg_jobs = round(summary["รวมวันออกงาน"].mean(), 1) if len(summary) else 0
        max_row = summary.iloc[0] if len(summary) else None
        total_weekend = int(summary["weekend_days"].sum())

        m1.metric("รวมวันออกงานทั้งหมด (คน-วัน)", f"{total_jobs} วัน")
        m2.metric("เฉลี่ยต่อคน", f"{avg_jobs} วัน")
        if max_row is not None and max_row["รวมวันออกงาน"] > 0:
            m3.metric(
                "งานแน่นสุด",
                f"{max_row['ชื่อครู']}",
                f"{int(max_row['รวมวันออกงาน'])} วัน",
                delta_color="inverse",
            )
        else:
            m3.metric("งานแน่นสุด", "-")
        m4.metric("รวมออกงานเสาร์-อาทิตย์", f"{total_weekend} วัน")

        # --- กราฟแท่งเปรียบเทียบภาระงาน ---
        st.markdown("---")
        c_chart, c_table = st.columns([1.2, 1.8])
        with c_chart:
            st.subheader("📈 เปรียบเทียบวันออกงานรายคน")
            chart_df = summary.set_index("ชื่อครู")[["สอน_ออกงาน", "อบรม_TTT", "งานแข่ง_Event"]]
            st.bar_chart(chart_df)

        with c_table:
            st.subheader("📋 ตารางสรุป Workload รายคน")
            st.dataframe(
                summary.rename(
                    columns={
                        "รวมวันออกงาน": "รวมออกงาน (วัน)",
                        "สอน_ออกงาน": "สอน/ออกงาน",
                        "อบรม_TTT": "TTT",
                        "งานแข่ง_Event": "แข่ง/Event",
                        "weekend_days": "ติด ส.-อา.",
                        "วันลา": "ลา (วัน)",
                    }
                ),
                use_container_width=True,
                hide_index=True,
            )

        # --- ดูรายละเอียดงานรายบุคคล ---
        st.markdown("---")
        st.subheader("🔎 เจาะลึกรายการงานของแต่ละคน")
        pick_teacher = st.selectbox(
            "เลือกครูเพื่อดูรายการวันที่และรายละเอียดงานทั้งหมด:",
            summary["ชื่อครู"].tolist(),
        )
        detail_df = df_filtered[
            (df_filtered["ชื่อครู"] == pick_teacher) & (df_filtered["เป็นวันทำงานหลัก"])
        ].sort_values("วันที่")

        if not detail_df.empty:
            detail_show = detail_df[["วันที่", "หมวดหมู่", "สถานะ"]].copy()
            detail_show["วันที่"] = detail_show["วันที่"].dt.strftime("%Y-%m-%d (%a)")
            st.dataframe(detail_show, use_container_width=True, hide_index=True)
        else:
            st.info(f"ไม่มีวันออกงานของ **{pick_teacher}** ในช่วงเวลาที่เลือก")

        # --- ตาราง Export CSV ---
        csv_data = summary.to_csv(index=False).encode("utf-8-sig")
        st.download_button(
            label="📥 ดาวน์โหลดสรุป Workload เป็น CSV",
            data=csv_data,
            file_name=f"workload_summary_{selected_month}.csv",
            mime="text/csv",
        )
else:
    st.info(
        "👈 กรุณาลากไฟล์ **Timetable Staff 2026** มาวางที่แถบด้านซ้าย"
        " (หรือวางไว้ในโฟลเดอร์เดียวกับ `workload_app.py`)"
    )