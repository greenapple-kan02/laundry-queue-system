from flask import Flask, render_template, request, redirect, url_for, session, flash
from functools import wraps
from db import get_connection
from datetime import datetime, timedelta,date
import re

app = Flask(__name__)
app.secret_key = "laundry-secret-key-2026"  # ใช้เข้ารหัส session เปลี่ยนเป็นอะไรก็ได้

# ชื่อผู้ใช้ / รหัสผ่าน ของเจ้าของร้าน 
OWNER_USERNAME = "owner"
OWNER_PASSWORD = "1234"
PROGRESS_STEPS = [("ST01", "รับฝากผ้า"), ("ST02", "รอดำเนินการ"), ("ST03", "กำลังดำเนินการ"),
                  ("ST04", "พร้อมรับคืน"), ("ST05", "รับคืนแล้ว")]
SHOP_NAME = "บริการรับซักอบรีด หมู่บ้าน 127"


def login_required(f):
    """Decorator เช็คว่า login แล้วหรือยัง ถ้ายังเด้งไปหน้า login"""
    @wraps(f)
    def decorated(*args, **kwargs):
        if not session.get("logged_in"):
            return redirect(url_for("owner_login"))
        return f(*args, **kwargs)
    return decorated

def clean_phone(raw):
    """ตัดช่องว่างและขีดออก เช่น 081-234-5678 -> 0812345678"""
    return re.sub(r"[\s\-]", "", raw or "")


def valid_phone(phone):
    """เบอร์ไทย 10 หลัก ขึ้นต้นด้วย 0"""
    return re.fullmatch(r"0\d{9}", phone) is not None

PER_PAGE = 10


def page_numbers(page, pages):
    if pages <= 7:
        return list(range(1, pages + 1))
    wanted = sorted({1, pages, page - 1, page, page + 1} & set(range(1, pages + 1)))
    nums, prev = [], 0
    for n in wanted:
        if n - prev > 1:
            nums.append(None)
        nums.append(n)
        prev = n
    return nums


def paginate(items, page_arg):
    try:
        page = int(page_arg)
    except (TypeError, ValueError):
        page = 1
    total = len(items)
    pages = max(1, -(-total // PER_PAGE))
    page = min(max(page, 1), pages)
    start = (page - 1) * PER_PAGE
    chunk = items[start:start + PER_PAGE]
    return chunk, {
        "page": page, "pages": pages, "total": total,
        "start": start + 1 if total else 0,
        "end": start + len(chunk),
        "nums": page_numbers(page, pages),
    }


def back_to(default_endpoint):
    """กลับหน้าเดิม (รวมเลขหน้า) หลังกดปุ่มในรายการ"""
    ref = request.referrer or ""
    if ref.startswith(request.host_url):
        return redirect(ref)
    return redirect(url_for(default_endpoint))


def fmt_qty(q):
    return f"{float(q):.2f}".rstrip("0").rstrip(".")

def generate_next_customer_id(cursor):
    cursor.execute("SELECT Customer_ID FROM Customer")
    max_num = 0
    for row in cursor.fetchall():
        m = re.search(r"(\d+)$", row["Customer_ID"])
        if m:
            max_num = max(max_num, int(m.group(1)))
    return f"C{max_num + 1:03d}"


def format_duration(td):
    if td < timedelta(0):
        td = timedelta(0)
    total_min = int(td.total_seconds() // 60)
    if total_min < 1:
        return "น้อยกว่า 1 นาที"
    days, rem = divmod(total_min, 1440)
    hours, minutes = divmod(rem, 60)
    parts = []
    if days:
        parts.append(f"{days} วัน")
    if hours:
        parts.append(f"{hours} ชม.")
    if minutes:
        parts.append(f"{minutes} นาที")
    return " ".join(parts)

def generate_next_order_id(cursor):
    cursor.execute("SELECT Order_ID FROM Laundry_Order ORDER BY Order_ID DESC LIMIT 1")
    last = cursor.fetchone()
    if last:
        last_id = last["Order_ID"] if isinstance(last, dict) else last[0]
        num = int(last_id[2:]) + 1
    else:
        num = 1
    return f"OR{num:03d}"

POINT_VALUE = 1        # 1 แต้ม = ส่วนลด 1 บาท
BAHT_PER_POINT = 50    # จ่ายทุก 50 บาท ได้ 1 แต้ม


def generate_next_payment_id(cursor):
    cursor.execute("SELECT Payment_ID FROM Payment")
    max_num = 0
    for row in cursor.fetchall():
        m = re.search(r"(\d+)$", row["Payment_ID"])
        if m:
            max_num = max(max_num, int(m.group(1)))
    return f"PAY{max_num + 1:03d}"


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/customer", methods=["GET", "POST"])
def customer():
    orders = None
    history = None
    cust = None
    stats = None
    active_history = []
    done_history = []
    error = None
    phone = ""
    order_id = ""

    if request.method == "POST":
        phone = request.form.get("phone", "").strip()
        order_id = request.form.get("order_id", "").strip()

        conn = get_connection()
        cursor = conn.cursor(dictionary=True)

        cursor.execute("SELECT * FROM Customer WHERE Phone = %s", (phone,))
        cust = cursor.fetchone()

        if not cust:
            error = "ไม่พบข้อมูลลูกค้าจากเบอร์โทรนี้"
        else:
            # ประวัติการสั่งซักทั้งหมดของลูกค้าคนนี้ (โชว์ฝั่งซ้าย)
            cursor.execute("""
                SELECT lo.Order_ID, lo.Dropoff_Time, lo.Due_Time,
                       COALESCE((SELECT SUM(od.Sub_Total) FROM Order_Detail od
                                 WHERE od.Order_ID = lo.Order_ID), 0) AS Total,
                       (SELECT so.Status_Name FROM Status s
                        JOIN Status_Order so ON s.Status_ID = so.Status_ID
                        WHERE s.Order_ID = lo.Order_ID
                        ORDER BY s.Track_ID DESC LIMIT 1) AS Latest_Status,
                       (SELECT s.Status_ID FROM Status s
                        WHERE s.Order_ID = lo.Order_ID
                        ORDER BY s.Track_ID DESC LIMIT 1) AS Latest_Status_ID,
                       (SELECT COUNT(*) FROM Payment p WHERE p.Order_ID = lo.Order_ID) AS Paid
                FROM Laundry_Order lo
                WHERE lo.Customer_ID = %s
                ORDER BY lo.Dropoff_Time DESC
            """, (cust["Customer_ID"],))
            history = cursor.fetchall()

            # แยกบิลที่ยังดำเนินการอยู่ กับบิลที่จบแล้ว (รับคืนแล้ว/ยกเลิก)
            now = datetime.now()
            active_history = sorted(
                [h for h in history if h["Latest_Status_ID"] not in ("ST05", "ST06")],
                key=lambda h: (0 if h["Latest_Status_ID"] == "ST04" else 1, h["Due_Time"])
            )
            for h in active_history:
                # บิลที่พร้อมรับคืนแล้ว ไม่นับว่าเลยกำหนด (ร้านทำเสร็จแล้ว)
                h["overdue"] = h["Latest_Status_ID"] != "ST04" and h["Due_Time"] < now
            done_history = [h for h in history if h["Latest_Status_ID"] in ("ST05", "ST06")]
            
            # ---- สรุปแต้มและการใช้บริการ (นับเฉพาะบิลที่ชำระแล้ว) ----
            cursor.execute("""
                SELECT COUNT(*) AS bills,
                       COALESCE(SUM(p.Total_Price - p.Discount_Amount), 0) AS spent,
                       COALESCE(SUM(p.Earned_Points), 0) AS earned,
                       COALESCE(SUM(p.Points_Used), 0) AS used
                FROM Payment p
                JOIN Laundry_Order lo ON p.Order_ID = lo.Order_ID
                WHERE lo.Customer_ID = %s
            """, (cust["Customer_ID"],))
            row = cursor.fetchone()
            pending = [h for h in history if not h["Paid"] and h["Latest_Status"] != "ยกเลิก"]
            stats = {
                "bills": int(row["bills"]),
                "spent": float(row["spent"]),
                "earned": int(row["earned"]),
                "used": int(row["used"]),
                "pending_bills": len(pending),
                "pending_points": int(sum(float(h["Total"]) for h in pending) // BAHT_PER_POINT),
            }

            # รายละเอียดออเดอร์ (โชว์ฝั่งขวา) กรองด้วยเลขออเดอร์ถ้ามีกรอก
            if order_id:
                cursor.execute(
                    "SELECT * FROM Laundry_Order WHERE Customer_ID = %s AND Order_ID = %s",
                    (cust["Customer_ID"], order_id)
                )
            else:
                cursor.execute(
                    "SELECT * FROM Laundry_Order WHERE Customer_ID = %s ORDER BY Dropoff_Time DESC",
                    (cust["Customer_ID"],)
                )
            found_orders = cursor.fetchall()

            if not found_orders:
                error = "ไม่พบออเดอร์ที่ตรงกับข้อมูลที่กรอก"
            else:
                orders = []
                for o in found_orders:
                    cursor.execute(
                        """SELECT so.Status_Name FROM Status s
                           JOIN Status_Order so ON s.Status_ID = so.Status_ID
                           WHERE s.Order_ID = %s
                           ORDER BY s.Track_ID DESC LIMIT 1""",
                        (o["Order_ID"],)
                    )
                    status_row = cursor.fetchone()
                    status_name = status_row["Status_Name"] if status_row else "ยังไม่มีสถานะ"

                    cursor.execute(
                        """SELECT st.Service_name AS Service_name, od.Quantity, st.Unit, od.Sub_Total
                           FROM Order_Detail od
                           JOIN Service_Type st ON od.Service_ID = st.Service_ID
                           WHERE od.Order_ID = %s""",
                        (o["Order_ID"],)
                    )
                    lines = cursor.fetchall()
                    total = sum(float(l["Sub_Total"]) for l in lines)

                    cursor.execute(
                        "SELECT * FROM Payment WHERE Order_ID = %s", (o["Order_ID"],)
                    )
                    payment = cursor.fetchone()
                    
                    cursor.execute(
                        """SELECT so.Status_Name, s.Status_ID, s.Updated_At, s.Note FROM Status s
                           JOIN Status_Order so ON s.Status_ID = so.Status_ID
                           WHERE s.Order_ID = %s ORDER BY s.Track_ID""",
                        (o["Order_ID"],)
                    )
                    steps = cursor.fetchall()

                    # ---- แถบความคืบหน้า (ไม่นับแถวบันทึกเหตุการณ์ที่มี Note) ----
                    main_steps = [st for st in steps if not st["Note"]]
                    current_id = main_steps[-1]["Status_ID"] if main_steps else None
                    cancelled = (current_id == "ST06")

                    reached = {}
                    for st in main_steps:
                        reached[st["Status_ID"]] = st["Updated_At"]

                    flow_ids = [sid for sid, _ in PROGRESS_STEPS]
                    if current_id == "ST05":
                        cur_idx = len(flow_ids)      # เสร็จครบทุกขั้น
                    elif current_id in flow_ids:
                        cur_idx = flow_ids.index(current_id)
                    else:
                        cur_idx = -1

                    progress = []
                    for i, (sid, label) in enumerate(PROGRESS_STEPS):
                        if i < cur_idx:
                            state = "done"
                        elif i == cur_idx:
                            state = "current"
                        else:
                            state = "todo"
                        progress.append({
                            "name": label,
                            "state": state,
                            "time": reached.get(sid) if state != "todo" else None,
                        })

                    orders.append({
                        "order": o,
                        "status": status_name,
                        "lines": lines,
                        "total": total,
                        "payment": payment,
                        "payment": payment,
                        "steps": steps,
                        "progress": progress,
                        "cancelled": cancelled
                    })

        conn.close()

    conn2 = get_connection()
    cursor2 = conn2.cursor(dictionary=True)
    cursor2.execute("SELECT Service_ID, Service_name , Unit, Price_Per_Unit FROM Service_Type")
    services = cursor2.fetchall()
    conn2.close()

    est_services = [
        {
            "id": s["Service_ID"],
            "name": s.get("Service_name") or s.get("Service_name"),
            "unit": s["Unit"],
            "price": float(s["Price_Per_Unit"]),
        }
        for s in services
    ]

    return render_template(
        "customer.html",
        cust=cust,
        history=history,
        active_history=active_history,
        done_history=done_history,
        orders=orders,
        error=error,
        phone=phone,
        order_id=order_id,
        services=services,
        est_services=est_services,
        stats=stats,
        point_value=POINT_VALUE,
        baht_per_point=BAHT_PER_POINT
    )
    

@app.route("/owner/login", methods=["GET", "POST"])
def owner_login():
    error = None
    if request.method == "POST":
        username = request.form.get("username", "")
        password = request.form.get("password", "")
        if username == OWNER_USERNAME and password == OWNER_PASSWORD:
            session["logged_in"] = True
            return redirect(url_for("owner_dashboard"))
        else:
            error = "ชื่อผู้ใช้หรือรหัสผ่านไม่ถูกต้อง"
    return render_template("login.html", error=error)


@app.route("/owner")
@login_required
def owner_dashboard():
    return render_template("owner_menu.html")


@app.route("/owner/dashboard")
@login_required
def owner_summary():
    conn = get_connection()
    cursor = conn.cursor(dictionary=True)

    cursor.execute("SELECT Status_ID, Status_Name FROM Status_Order ORDER BY Status_ID")
    status_list = cursor.fetchall()

    cursor.execute("""
        SELECT lo.Order_ID, lo.Dropoff_Time,
               (SELECT s.Status_ID FROM Status s
                WHERE s.Order_ID = lo.Order_ID
                ORDER BY s.Track_ID DESC LIMIT 1) AS Status_ID,
               (SELECT COUNT(*) FROM Payment p WHERE p.Order_ID = lo.Order_ID) AS Paid
        FROM Laundry_Order lo
    """)
    orders = cursor.fetchall()

    cursor.execute("SELECT COALESCE(SUM(Total_Price - Discount_Amount), 0) AS revenue FROM Payment")
    revenue = cursor.fetchone()["revenue"]
    conn.close()

    # นับออเดอร์ตามสถานะล่าสุด
    status_count = {s["Status_ID"]: 0 for s in status_list}
    for o in orders:
        if o["Status_ID"] in status_count:
            status_count[o["Status_ID"]] += 1

    today = date.today()
    today_orders = sum(1 for o in orders if o["Dropoff_Time"].date() == today)
    in_progress = sum(status_count.get(k, 0) for k in ("ST01", "ST02", "ST03"))
    waiting_pickup = status_count.get("ST04", 0)
    unpaid = sum(1 for o in orders if not o["Paid"] and o["Status_ID"] != "ST06")

    cards = [
        {"icon": "📋", "num": today_orders, "label": "ออเดอร์วันนี้"},
        {"icon": "🧺", "num": in_progress, "label": "งานที่ยังไม่เสร็จ"},
        {"icon": "🛍️", "num": waiting_pickup, "label": "รอลูกค้ารับคืน"},
        {"icon": "💳", "num": unpaid, "label": "ยังไม่ชำระเงิน"},
        {"icon": "💰", "num": f"{float(revenue):,.0f}", "label": "รายได้รวม (บาท)"},
    ]

    # กราฟแท่ง: ออเดอร์ 7 วันล่าสุด
    days = [today - timedelta(days=i) for i in range(6, -1, -1)]
    day_counts = [sum(1 for o in orders if o["Dropoff_Time"].date() == d) for d in days]
    max_count = max(day_counts) or 1
    bars = [
        {"label": d.strftime("%d/%m"), "count": c, "pct": round(c / max_count * 85)}
        for d, c in zip(days, day_counts)
    ]

    # กราฟโดนัท: สัดส่วนสถานะ
    colors = {
        "ST01": "#9CC5A8", "ST02": "#D9C86B", "ST03": "#5FAE86",
        "ST04": "#244C3B", "ST05": "#7FA08F", "ST06": "#E08E7B",
    }
    total_orders = len(orders)
    legend = []
    parts = []
    start = 0.0
    for s in status_list:
        cnt = status_count[s["Status_ID"]]
        color = colors.get(s["Status_ID"], "#778177")
        legend.append({"name": s["Status_Name"], "count": cnt, "color": color})
        if cnt > 0 and total_orders > 0:
            end = start + cnt / total_orders * 100
            parts.append(f"{color} {start:.2f}% {end:.2f}%")
            start = end
    donut_style = ("conic-gradient(" + ", ".join(parts) + ")") if parts else "#DDE9DD"

    thai_months = ["ม.ค.", "ก.พ.", "มี.ค.", "เม.ย.", "พ.ค.", "มิ.ย.",
                   "ก.ค.", "ส.ค.", "ก.ย.", "ต.ค.", "พ.ย.", "ธ.ค."]
    today_text = f"{today.day} {thai_months[today.month - 1]} {today.year + 543}"

    return render_template(
        "owner_summary.html",
        cards=cards, bars=bars, legend=legend, donut_style=donut_style,
        total_orders=total_orders, today_text=today_text
    )

@app.route("/owner/customers")
@login_required
def owner_customers():
    conn = get_connection()
    cursor = conn.cursor(dictionary=True, buffered=True)
    cursor.execute("SELECT * FROM Customer ORDER BY LENGTH(Customer_ID), Customer_ID")
    customers = cursor.fetchall()
    conn.close()
    customers, pg = paginate(customers, request.args.get("page"))
    return render_template("owner_customers.html", customers=customers, pg=pg)


@app.route("/owner/customers/add", methods=["GET", "POST"])
@login_required
def owner_customer_add():
    conn = get_connection()
    cursor = conn.cursor(dictionary=True, buffered=True)
    error = None
    warning = None
    form = {"Name": "", "Phone": "", "House_Number": ""}

    if request.method == "POST":
        form["Name"] = request.form.get("name", "").strip()
        form["Phone"] = clean_phone(request.form.get("phone", ""))
        form["House_Number"] = request.form.get("house_number", "").strip()
        confirmed = request.form.get("confirm_dup") == "1"

        if not form["Name"]:
            error = "กรุณากรอกชื่อ"
        elif not valid_phone(form["Phone"]):
            error = "เบอร์โทรต้องเป็นตัวเลข 10 หลัก ขึ้นต้นด้วย 0"
        else:
            cursor.execute("SELECT Name FROM Customer WHERE Phone = %s", (form["Phone"],))
            dup_phone = cursor.fetchone()
            if dup_phone:
                error = f"เบอร์นี้ถูกใช้แล้วโดย {dup_phone['Name']}"
            else:
                same = None
                if form["House_Number"] and not confirmed:
                    cursor.execute(
                        "SELECT Customer_ID, Phone FROM Customer "
                        "WHERE TRIM(Name) = %s AND TRIM(COALESCE(House_Number, '')) = %s LIMIT 1",
                        (form["Name"], form["House_Number"])
                    )
                    same = cursor.fetchone()

                if same:
                    warning = (f"มีลูกค้าชื่อ {form['Name']} บ้านเลขที่ {form['House_Number']} อยู่แล้ว "
                               f"(รหัส {same['Customer_ID']} เบอร์ {same['Phone']}) "
                               "ถ้าเป็นคนละคนกัน กดปุ่มยืนยันด้านล่างเพื่อเพิ่ม")
                else:
                    new_id = generate_next_customer_id(cursor)
                    try:
                        cursor2 = conn.cursor()
                        cursor2.execute(
                            "INSERT INTO Customer (Customer_ID, Name, Phone, House_Number, Point_Balance) "
                            "VALUES (%s,%s,%s,%s,0)",
                            (new_id, form["Name"], form["Phone"], form["House_Number"])
                        )
                        conn.commit()
                        conn.close()
                        flash(f"เพิ่มลูกค้า {form['Name']} (รหัส {new_id}) แล้ว", "success")
                        return redirect(url_for("owner_customers"))
                    except Exception as e:
                        error = f"เพิ่มข้อมูลไม่สำเร็จ: {e}"

    next_id = generate_next_customer_id(cursor)
    conn.close()
    return render_template("customer_form.html", mode="add", customer=form,
                           error=error, warning=warning, next_id=next_id)

@app.route("/owner/customers/edit/<customer_id>", methods=["GET", "POST"])
@login_required
def owner_customer_edit(customer_id):
    conn = get_connection()
    cursor = conn.cursor(dictionary=True, buffered=True)
    cursor.execute("SELECT * FROM Customer WHERE Customer_ID = %s", (customer_id,))
    customer = cursor.fetchone()

    if not customer:
        conn.close()
        flash("ไม่พบลูกค้ารายนี้", "error")
        return redirect(url_for("owner_customers"))

    error = None
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        phone = clean_phone(request.form.get("phone", ""))
        house = request.form.get("house_number", "").strip()

        # เก็บค่าที่กรอกไว้แสดงในฟอร์มต่อ ถ้ามี error
        customer["Name"], customer["Phone"], customer["House_Number"] = name, phone, house

        if not name:
            error = "กรุณากรอกชื่อ"
        elif not valid_phone(phone):
            error = "เบอร์โทรต้องเป็นตัวเลข 10 หลัก ขึ้นต้นด้วย 0"
        else:
            cursor.execute(
                "SELECT Name FROM Customer WHERE Phone = %s AND Customer_ID <> %s",
                (phone, customer_id)
            )
            dup = cursor.fetchone()
            if dup:
                error = f"เบอร์นี้ถูกใช้แล้วโดย {dup['Name']}"
            else:
                cursor2 = conn.cursor()
                cursor2.execute(
                    "UPDATE Customer SET Name=%s, Phone=%s, House_Number=%s WHERE Customer_ID=%s",
                    (name, phone, house, customer_id)
                )
                conn.commit()
                conn.close()
                flash(f"แก้ไขข้อมูล {name} แล้ว", "success")
                return redirect(url_for("owner_customers"))

    conn.close()
    return render_template("customer_form.html", mode="edit", customer=customer, error=error)

@app.route("/owner/customers/delete/<customer_id>", methods=["POST"])
@login_required
def owner_customer_delete(customer_id):
    conn = get_connection()
    cursor = conn.cursor(dictionary=True, buffered=True)
    cursor.execute("SELECT Name FROM Customer WHERE Customer_ID = %s", (customer_id,))
    cust = cursor.fetchone()
    cursor.execute("SELECT COUNT(*) AS n FROM Laundry_Order WHERE Customer_ID = %s", (customer_id,))
    n = cursor.fetchone()["n"]

    if not cust:
        flash("ไม่พบลูกค้ารายนี้", "error")
    elif n > 0:
        flash(f"ลบ {cust['Name']} ไม่ได้ เพราะมีประวัติออเดอร์ {n} บิล (ระบบเก็บไว้เพื่อไม่ให้ประวัติและยอดขายหาย)", "error")
    else:
        cursor2 = conn.cursor()
        cursor2.execute("DELETE FROM Customer WHERE Customer_ID = %s", (customer_id,))
        conn.commit()
        flash(f"ลบลูกค้า {cust['Name']} แล้ว", "success")
    conn.close()
    return back_to("owner_customers")

@app.route("/owner/orders")
@login_required
def owner_orders():
    conn = get_connection()
    cursor = conn.cursor(dictionary=True, buffered=True)
    cursor.execute("""
        SELECT lo.Order_ID, lo.Dropoff_Time, lo.Due_Time,
               CONCAT(c.Name, IF(c.House_Number IS NULL OR c.House_Number = '', '',
                      CONCAT(' (บ้าน ', c.House_Number, ')'))) AS Customer_Name,
               (SELECT s.Status_ID FROM Status s
                WHERE s.Order_ID = lo.Order_ID ORDER BY s.Track_ID DESC LIMIT 1) AS Status_ID,
               (SELECT so.Status_Name FROM Status s
                JOIN Status_Order so ON s.Status_ID = so.Status_ID
                WHERE s.Order_ID = lo.Order_ID ORDER BY s.Track_ID DESC LIMIT 1) AS latest_status,
               (SELECT COUNT(*) FROM Payment p WHERE p.Order_ID = lo.Order_ID) AS Paid
        FROM Laundry_Order lo
        JOIN Customer c ON lo.Customer_ID = c.Customer_ID
        ORDER BY lo.Dropoff_Time DESC, lo.Order_ID DESC
    """)
    orders = cursor.fetchall()
    conn.close()
    orders, pg = paginate(orders, request.args.get("page"))
    return render_template("owner_orders.html", orders=orders, pg=pg)

@app.route("/owner/orders/add", methods=["GET", "POST"])
@login_required
def owner_order_add():
    conn = get_connection()
    cursor = conn.cursor(dictionary=True, buffered=True)
    error = None

    if request.method == "POST":
        customer_id = request.form.get("customer_id")
        due_option = request.form.get("due_option")
        due_custom = request.form.get("due_time")
        service_ids = request.form.getlist("service_id[]")
        quantities = request.form.getlist("quantity[]")

        rows = [(s, q) for s, q in zip(service_ids, quantities) if s and q]
        now = datetime.now()
        due_time = None

        if due_option == "custom":
            try:
                due_time = datetime.strptime(due_custom, "%Y-%m-%dT%H:%M")
            except (TypeError, ValueError):
                due_time = None
        elif due_option and due_option.isdigit():
            due_time = (now + timedelta(days=int(due_option))).replace(
                hour=18, minute=0, second=0, microsecond=0
            )
            if due_time <= now:
                due_time = now + timedelta(hours=3)

        try:
            qty_ok = all(float(q) > 0 for _, q in rows)
        except ValueError:
            qty_ok = False

        if not customer_id or not due_time or not rows:
            error = "กรุณาเลือกลูกค้า กำหนดนัดรับคืน และอย่างน้อย 1 บริการ"
        elif not qty_ok:
            error = "จำนวนต้องเป็นตัวเลขมากกว่า 0"
        elif due_time <= now:
            error = "วันนัดรับคืนต้องอยู่หลังเวลารับผ้า"
        else:
            new_order_id = generate_next_order_id(cursor)

            cursor2 = conn.cursor()
            cursor2.execute(
                "INSERT INTO Laundry_Order (Order_ID, Dropoff_Time, Due_Time, Customer_ID) VALUES (%s,%s,%s,%s)",
                (new_order_id, now, due_time, customer_id)
            )

            for service_id, qty in rows:
                cursor.execute("SELECT Price_Per_Unit FROM Service_Type WHERE Service_ID = %s", (service_id,))
                price = cursor.fetchone()["Price_Per_Unit"]
                sub_total = float(qty) * float(price)
                cursor2.execute(
                    "INSERT INTO Order_Detail (Order_ID, Service_ID, Quantity, Sub_Total) VALUES (%s,%s,%s,%s)",
                    (new_order_id, service_id, qty, sub_total)
                )

            cursor2.execute(
                "INSERT INTO Status (Order_ID, Status_ID) VALUES (%s, 'ST01')",
                (new_order_id,)
            )

            conn.commit()
            conn.close()
            flash(f"สร้างบิล {new_order_id} แล้ว", "success")
            return redirect(url_for("owner_orders"))

    cursor.execute("SELECT * FROM Customer ORDER BY Name")
    customers = cursor.fetchall()
    cursor.execute("SELECT Service_ID, Service_name AS Service_name, Unit, Price_Per_Unit FROM Service_Type ORDER BY Service_ID")
    services = cursor.fetchall()
    conn.close()

    return render_template("order_form.html", customers=customers, services=services, error=error)


@app.route("/owner/orders/edit/<order_id>", methods=["GET", "POST"])
@login_required
def owner_order_edit(order_id):
    conn = get_connection()
    cursor = conn.cursor(dictionary=True, buffered=True)
    cursor.execute("""
        SELECT lo.*,
               CONCAT(c.Name, IF(c.House_Number IS NULL OR c.House_Number = '', '',
                      CONCAT(' (บ้าน ', c.House_Number, ')'))) AS Customer_Name
        FROM Laundry_Order lo
        JOIN Customer c ON lo.Customer_ID = c.Customer_ID
        WHERE lo.Order_ID = %s
    """, (order_id,))
    order = cursor.fetchone()
    if not order:
        conn.close()
        flash("ไม่พบบิลนี้", "error")
        return redirect(url_for("owner_orders"))

    cursor.execute("SELECT 1 FROM Payment WHERE Order_ID = %s", (order_id,))
    locked = cursor.fetchone() is not None   # ชำระแล้ว: แก้ได้เฉพาะวันนัดรับคืน

    cursor.execute(
        "SELECT Status_ID FROM Status WHERE Order_ID = %s ORDER BY Track_ID DESC LIMIT 1",
        (order_id,)
    )
    last = cursor.fetchone()
    if last and last["Status_ID"] == "ST06":
        conn.close()
        flash("บิลที่ยกเลิกแล้วแก้ไขไม่ได้", "error")
        return redirect(url_for("owner_orders"))

    cursor.execute("""
        SELECT od.Detail_ID, od.Service_ID, od.Quantity, od.Sub_Total,
               st.Service_Name AS Service_Name, st.Unit
        FROM Order_Detail od
        JOIN Service_Type st ON od.Service_ID = st.Service_ID
        WHERE od.Order_ID = %s ORDER BY od.Detail_ID
    """, (order_id,))
    old_lines = cursor.fetchall()
    old_by_id = {str(l["Detail_ID"]): l for l in old_lines}
    old_total = sum(float(l["Sub_Total"]) for l in old_lines)

    cursor.execute("""
        SELECT Service_ID, Service_Name AS Service_Name, Unit, Price_Per_Unit
        FROM Service_Type ORDER BY Service_ID
    """)
    services = cursor.fetchall()
    price_of = {s["Service_ID"]: float(s["Price_Per_Unit"]) for s in services}

    def row_of(detail_id, service_id, quantity):
        old = old_by_id.get(detail_id)
        orig_price = None
        if old and float(old["Quantity"]) > 0:
            orig_price = float(old["Sub_Total"]) / float(old["Quantity"])
        return {
            "detail_id": detail_id if old else "",
            "service_id": service_id,
            "quantity": quantity,
            "orig_service": old["Service_ID"] if old else "",
            "orig_price": orig_price,
        }

    rows = [row_of(str(l["Detail_ID"]), l["Service_ID"], fmt_qty(l["Quantity"]))
            for l in old_lines]
    due_value = order["Due_Time"].strftime("%Y-%m-%dT%H:%M")
    error = None

    if request.method == "POST":
        due_value = request.form.get("due_time") or due_value
        try:
            due_time = datetime.strptime(request.form.get("due_time", ""), "%Y-%m-%dT%H:%M")
        except ValueError:
            due_time = None

        new_rows = []
        if not locked:
            for d_id, s_id, q in zip(request.form.getlist("detail_id[]"),
                                      request.form.getlist("service_id[]"),
                                      request.form.getlist("quantity[]")):
                q = q.strip()
                if not s_id and not q:
                    continue   # แถวว่าง = ลบรายการนั้น
                new_rows.append({"detail_id": d_id, "service_id": s_id, "quantity": q})
            rows = [row_of(r["detail_id"], r["service_id"], r["quantity"])
                    for r in new_rows] or [row_of("", "", "")]

        if not due_time:
            error = "กรุณาเลือกวันและเวลานัดรับคืน"
        elif due_time <= order["Dropoff_Time"]:
            error = "วันนัดรับคืนต้องอยู่หลังเวลารับผ้า"
        elif not locked:
            if not new_rows:
                error = "ต้องมีรายการบริการอย่างน้อย 1 รายการ"
            else:
                for r in new_rows:
                    try:
                        qty = round(float(r["quantity"]), 2)
                    except ValueError:
                        qty = 0
                    if r["service_id"] not in price_of:
                        error = "กรุณาเลือกบริการให้ครบทุกแถว"
                        break
                    if not (0 < qty <= 100000):
                        error = "จำนวนต้องเป็นตัวเลขมากกว่า 0 และไม่เกิน 100,000"
                        break
                    old = old_by_id.get(r["detail_id"])
                    if old and old["Service_ID"] == r["service_id"] and float(old["Quantity"]) > 0:
                        # บริการเดิม: คงราคาเดิมของบิล
                        unit_price = float(old["Sub_Total"]) / float(old["Quantity"])
                    else:
                        unit_price = price_of[r["service_id"]]
                    r["qty"] = qty
                    r["sub"] = round(qty * unit_price, 2)

        if not error:
            try:
                cursor2 = conn.cursor()
                notes = []

                if not locked:
                    old_sig = sorted((l["Service_ID"], round(float(l["Quantity"]), 2),
                                      round(float(l["Sub_Total"]), 2)) for l in old_lines)
                    new_sig = sorted((r["service_id"], r["qty"], r["sub"]) for r in new_rows)
                    new_total = round(sum(r["sub"] for r in new_rows), 2)

                    kept = set()
                    for r in new_rows:
                        old = old_by_id.get(r["detail_id"])
                        if old:
                            kept.add(str(old["Detail_ID"]))
                            cursor2.execute(
                                "UPDATE Order_Detail SET Service_ID=%s, Quantity=%s, Sub_Total=%s "
                                "WHERE Detail_ID=%s AND Order_ID=%s",
                                (r["service_id"], r["qty"], r["sub"], old["Detail_ID"], order_id)
                            )
                        else:
                            cursor2.execute(
                                "INSERT INTO Order_Detail (Order_ID, Service_ID, Quantity, Sub_Total) "
                                "VALUES (%s,%s,%s,%s)",
                                (order_id, r["service_id"], r["qty"], r["sub"])
                            )
                    for d_id in old_by_id:
                        if d_id not in kept:
                            cursor2.execute(
                                "DELETE FROM Order_Detail WHERE Detail_ID=%s AND Order_ID=%s",
                                (d_id, order_id)
                            )
                    if old_sig != new_sig:
                        notes.append(f"แก้ไขรายการบริการ ยอดรวมจาก {old_total:,.2f} เป็น {new_total:,.2f} บาท")

                old_due = order["Due_Time"].replace(second=0, microsecond=0)
                if due_time != old_due:
                    notes.append(f"แก้ไขวันนัดรับคืน จาก {old_due.strftime('%d/%m/%Y %H:%M')} "
                                 f"เป็น {due_time.strftime('%d/%m/%Y %H:%M')}")

                cursor2.execute("UPDATE Laundry_Order SET Due_Time = %s WHERE Order_ID = %s",
                                (due_time, order_id))
                if last:
                    for note in notes:
                        cursor2.execute(
                            "INSERT INTO Status (Order_ID, Status_ID, Note) VALUES (%s, %s, %s)",
                            (order_id, last["Status_ID"], note)
                        )
                conn.commit()
                conn.close()
                flash(f"แก้ไขบิล {order_id} แล้ว" if notes else "ไม่มีการเปลี่ยนแปลงข้อมูล", "success")
                return redirect(url_for("owner_orders"))
            except Exception as e:
                conn.rollback()
                error = f"บันทึกไม่สำเร็จ: {e}"

    conn.close()
    return render_template(
        "order_edit.html", order=order, rows=rows, services=services,
        price_map=price_of, old_lines=old_lines, old_total=old_total,
        locked=locked, error=error, due_value=due_value
    )


@app.route("/owner/orders/cancel/<order_id>", methods=["POST"])
@login_required
def owner_order_cancel(order_id):
    conn = get_connection()
    cursor = conn.cursor(dictionary=True, buffered=True)
    cursor.execute("SELECT 1 FROM Payment WHERE Order_ID = %s", (order_id,))
    if cursor.fetchone():
        flash("บิลที่ชำระเงินแล้วยกเลิกไม่ได้", "error")
    else:
        cursor.execute("SELECT Status_ID FROM Status WHERE Order_ID = %s ORDER BY Track_ID DESC LIMIT 1",
                       (order_id,))
        last = cursor.fetchone()
        if last and last["Status_ID"] == "ST06":
            flash("บิลนี้ถูกยกเลิกไปแล้ว", "error")
        else:
            cursor2 = conn.cursor()
            cursor2.execute("INSERT INTO Status (Order_ID, Status_ID) VALUES (%s, 'ST06')", (order_id,))
            conn.commit()
            flash(f"ยกเลิกบิล {order_id} แล้ว", "success")
    conn.close()
    return back_to("owner_orders")


@app.route("/owner/orders/delete/<order_id>", methods=["POST"])
@login_required
def owner_order_delete(order_id):
    conn = get_connection()
    cursor = conn.cursor(dictionary=True, buffered=True)
    cursor.execute("SELECT 1 FROM Payment WHERE Order_ID = %s", (order_id,))
    if cursor.fetchone():
        flash("บิลที่ชำระเงินแล้วลบไม่ได้", "error")
    else:
        try:
            cursor2 = conn.cursor()
            cursor2.execute("DELETE FROM Order_Detail WHERE Order_ID = %s", (order_id,))
            cursor2.execute("DELETE FROM Status WHERE Order_ID = %s", (order_id,))
            cursor2.execute("DELETE FROM Laundry_Order WHERE Order_ID = %s", (order_id,))
            conn.commit()
            flash(f"ลบบิล {order_id} แล้ว", "success")
        except Exception as e:
            conn.rollback()
            flash(f"ลบไม่สำเร็จ: {e}", "error")
    conn.close()
    return back_to("owner_orders")

@app.route("/owner/orders/history/<order_id>")
@login_required
def owner_order_history(order_id):
    conn = get_connection()
    cursor = conn.cursor(dictionary=True, buffered=True)
    cursor.execute("""
        SELECT lo.Order_ID, lo.Dropoff_Time, lo.Due_Time, CONCAT(c.Name, IF(c.House_Number IS NULL OR c.House_Number = '', '', CONCAT(' (บ้าน ', c.House_Number, ')'))) AS Customer_Name
        FROM Laundry_Order lo
        JOIN Customer c ON lo.Customer_ID = c.Customer_ID
        WHERE lo.Order_ID = %s
    """, (order_id,))
    order = cursor.fetchone()
    if not order:
        conn.close()
        flash("ไม่พบบิลนี้", "error")
        return redirect(url_for("owner_orders"))

    cursor.execute("""
        SELECT s.Track_ID, s.Status_ID, so.Status_Name, s.Updated_At, s.Note
        FROM Status s
        JOIN Status_Order so ON s.Status_ID = so.Status_ID
        WHERE s.Order_ID = %s
        ORDER BY s.Track_ID
    """, (order_id,))
    steps = cursor.fetchall()
    conn.close()

    for st in steps:
        st["duration"] = None
        st["ongoing"] = False
        st["current"] = False

    # คิดระยะเวลาเฉพาะแถวสถานะจริง (ไม่นับแถวบันทึกเหตุการณ์)
    now = datetime.now()
    main = [st for st in steps if not st["Note"]]
    for i, st in enumerate(main):
        start = st["Updated_At"]
        is_last = (i == len(main) - 1)
        terminal = st["Status_ID"] in ("ST05", "ST06")
        if not start:
            st["duration"] = None
        elif not is_last:
            nxt = main[i + 1]["Updated_At"]
            st["duration"] = format_duration(nxt - start) if nxt else None
        elif terminal:
            st["duration"] = None
        else:
            st["duration"] = format_duration(now - start)
        st["ongoing"] = is_last and not terminal
        st["current"] = is_last

    total = None
    if main and main[0]["Updated_At"] and main[-1]["Status_ID"] == "ST05" and main[-1]["Updated_At"]:
        total = format_duration(main[-1]["Updated_At"] - main[0]["Updated_At"])

    return render_template("order_history.html", order=order, steps=steps, total=total)

@app.route("/owner/orders/receipt/<order_id>")
@login_required
def owner_order_receipt(order_id):
    conn = get_connection()
    cursor = conn.cursor(dictionary=True, buffered=True)
    cursor.execute("""
        SELECT lo.Order_ID, lo.Dropoff_Time, lo.Due_Time,
               CONCAT(c.Name, IF(c.House_Number IS NULL OR c.House_Number = '', '', CONCAT(' (บ้าน ', c.House_Number, ')'))) AS Customer_Name, c.Phone, c.House_Number, c.Point_Balance
        FROM Laundry_Order lo
        JOIN Customer c ON lo.Customer_ID = c.Customer_ID
        WHERE lo.Order_ID = %s
    """, (order_id,))
    order = cursor.fetchone()
    if not order:
        conn.close()
        flash("ไม่พบบิลนี้", "error")
        return redirect(url_for("owner_orders"))

    cursor.execute("""
        SELECT st.Service_name AS Service_name, st.Unit, od.Quantity, od.Sub_Total
        FROM Order_Detail od
        JOIN Service_Type st ON od.Service_ID = st.Service_ID
        WHERE od.Order_ID = %s
        ORDER BY od.Detail_ID
    """, (order_id,))
    items = cursor.fetchall()

    cursor.execute("SELECT * FROM Payment WHERE Order_ID = %s", (order_id,))
    payment = cursor.fetchone()

    cursor.execute(
        "SELECT Status_ID FROM Status WHERE Order_ID = %s ORDER BY Track_ID DESC LIMIT 1",
        (order_id,)
    )
    last = cursor.fetchone()
    conn.close()

    cancelled = bool(last and last["Status_ID"] == "ST06")

    lines = []
    total = 0.0
    for it in items:
        qty = float(it["Quantity"])
        sub = float(it["Sub_Total"])
        lines.append({
            "name": it["Service_name"],
            "unit": it["Unit"],
            "qty": qty,
            "unit_price": (sub / qty) if qty else 0.0,
            "sub": sub,
        })
        total += sub

    if payment:
        mode = "paid"
        doc_title = "ใบเสร็จรับเงิน"
        total_price = float(payment["Total_Price"])
        discount = float(payment["Discount_Amount"] or 0)
    else:
        mode = "cancelled" if cancelled else "unpaid"
        doc_title = "ใบรับฝากผ้า (ยกเลิก)" if cancelled else "ใบรับฝากผ้า / ใบแจ้งยอด"
        total_price = total
        discount = 0.0
    net = total_price - discount

    return render_template(
        "receipt.html",
        order=order, lines=lines, payment=payment, mode=mode,
        doc_title=doc_title, total_price=total_price, discount=discount, net=net,
        printed_at=datetime.now().strftime("%d/%m/%Y %H:%M"),
        shop_name=SHOP_NAME
    )

REPORT_MONTHS = ["ม.ค.", "ก.พ.", "มี.ค.", "เม.ย.", "พ.ค.", "มิ.ย.",
                 "ก.ค.", "ส.ค.", "ก.ย.", "ต.ค.", "พ.ย.", "ธ.ค."]
REPORT_RANGES = [("7", "7 วัน"), ("30", "30 วัน"), ("month", "เดือนนี้"), ("all", "ทั้งหมด")]


@app.route("/owner/reports")
@login_required
def owner_reports():
    range_key = request.args.get("range", "30")
    if range_key not in ("7", "30", "month", "all"):
        range_key = "30"

    today = date.today()
    if range_key == "7":
        start_date = today - timedelta(days=6)
    elif range_key == "30":
        start_date = today - timedelta(days=29)
    elif range_key == "month":
        start_date = today.replace(day=1)
    else:
        start_date = None

    conn = get_connection()
    cursor = conn.cursor(dictionary=True, buffered=True)
    cursor.execute("""
        SELECT lo.Order_ID, lo.Dropoff_Time, lo.Customer_ID,
               CONCAT(c.Name, IF(c.House_Number IS NULL OR c.House_Number = '', '',
                      CONCAT(' (บ้าน ', c.House_Number, ')'))) AS Customer_Name,
               (SELECT s.Status_ID FROM Status s
                WHERE s.Order_ID = lo.Order_ID
                ORDER BY s.Track_ID DESC LIMIT 1) AS Status_ID,
               COALESCE((SELECT SUM(od.Sub_Total) FROM Order_Detail od
                         WHERE od.Order_ID = lo.Order_ID), 0) AS Total,
               p.Payment_ID, p.Total_Price, p.Discount_Amount,
               p.Earned_Points, p.Points_Used, p.Paid_At
        FROM Laundry_Order lo
        JOIN Customer c ON lo.Customer_ID = c.Customer_ID
        LEFT JOIN Payment p ON p.Order_ID = lo.Order_ID
    """)
    all_orders = cursor.fetchall()
    cursor.execute("""
        SELECT od.Order_ID, od.Service_ID, st.Service_Name AS Service_Name, st.Unit,
               od.Quantity, od.Sub_Total
        FROM Order_Detail od
        JOIN Service_Type st ON od.Service_ID = st.Service_ID
    """)
    all_lines = cursor.fetchall()
    conn.close()

    def in_range(d):
        return start_date is None or d >= start_date

    def pay_day(o):
        # ถ้าไม่มีวันที่ชำระ (ข้อมูลเก่า) ใช้วันที่รับผ้าแทน
        return (o["Paid_At"] or o["Dropoff_Time"]).date()

    def net_of(o):
        return float(o["Total_Price"]) - float(o["Discount_Amount"] or 0)

    # บิลที่รับผ้าในช่วงนี้ (ใช้กับจำนวนบิล / บริการ / ลูกค้า)
    orders = [o for o in all_orders if in_range(o["Dropoff_Time"].date())]
    valid = [o for o in orders if o["Status_ID"] != "ST06"]
    cancelled_count = len(orders) - len(valid)
    valid_ids = {o["Order_ID"] for o in valid}

    # การชำระเงินที่เกิดขึ้นในช่วงนี้ (ใช้กับรายได้ / กราฟ)
    pays = [o for o in all_orders
            if o["Payment_ID"] and o["Status_ID"] != "ST06" and in_range(pay_day(o))]

    revenue = sum(net_of(o) for o in pays)
    discount_total = sum(float(o["Discount_Amount"] or 0) for o in pays)
    earned_total = sum(int(o["Earned_Points"] or 0) for o in pays)
    used_total = sum(int(o["Points_Used"] or 0) for o in pays)
    avg_bill = revenue / len(pays) if pays else 0

    paid_bills = [o for o in valid if o["Payment_ID"]]
    unpaid = [o for o in valid if not o["Payment_ID"]]
    unpaid_total = sum(float(o["Total"]) for o in unpaid)

    cards = [
        {"icon": "💰", "num": f"{revenue:,.0f}", "label": "รายได้ที่รับแล้ว (บาท)",
         "sub": f"จาก {len(pays)} บิลที่ชำระในช่วงนี้"},
        {"icon": "🧾", "num": len(valid), "label": "บิลที่รับผ้าในช่วงนี้ (ไม่รวมยกเลิก)",
         "sub": f"ชำระแล้ว {len(paid_bills)} · ค้างชำระ {len(unpaid)} · ยกเลิก {cancelled_count}"},
        {"icon": "💳", "num": f"{unpaid_total:,.0f}", "label": "ยอดค้างชำระ (บาท)",
         "sub": f"{len(unpaid)} บิล"},
        {"icon": "📈", "num": f"{avg_bill:,.0f}", "label": "เฉลี่ยต่อบิล (บาท)",
         "sub": "เฉพาะบิลที่ชำระในช่วงนี้"},
        {"icon": "🎁", "num": f"{discount_total:,.0f}", "label": "ส่วนลดจากแต้ม (บาท)",
         "sub": f"แจกแต้ม {earned_total:,} · ใช้ {used_total:,}"},
    ]

    # ---- กราฟแท่ง: รายได้ตามวันที่ชำระเงิน (ช่วง "ทั้งหมด" แบ่งเป็นรายเดือน) ----
    by_month = (range_key == "all")
    buckets = []
    if by_month:
        first = min((pay_day(o) for o in pays), default=today)
        y, m = first.year, first.month
        while (y, m) <= (today.year, today.month):
            buckets.append({"key": (y, m), "label": f"{REPORT_MONTHS[m - 1]} {str(y + 543)[-2:]}",
                            "revenue": 0.0, "bills": 0})
            m += 1
            if m > 12:
                m, y = 1, y + 1
    else:
        d = start_date
        while d <= today:
            buckets.append({"key": d, "label": d.strftime("%d/%m"), "revenue": 0.0, "bills": 0})
            d += timedelta(days=1)

    index = {b["key"]: b for b in buckets}
    for o in pays:
        d = pay_day(o)
        b = index.get((d.year, d.month) if by_month else d)
        if b is None:
            continue
        b["bills"] += 1
        b["revenue"] += net_of(o)

    n = len(buckets)
    step = 1 if n <= 10 else (2 if n <= 16 else 5)
    max_rev = max((b["revenue"] for b in buckets), default=0) or 1
    bars = []
    for i, b in enumerate(buckets):
        bars.append({
            "label": b["label"] if i % step == 0 else "",
            "full_label": b["label"],
            "revenue": b["revenue"],
            "bills": b["bills"],
            "pct": round(b["revenue"] / max_rev * 85) if b["revenue"] > 0 else 0,
            "show_num": b["revenue"] > 0 and n <= 14,
        })

    # ---- บริการที่ขายดี (บิลที่รับผ้าในช่วงนี้ ไม่รวมยกเลิก) ----
    svc = {}
    for l in all_lines:
        if l["Order_ID"] not in valid_ids:
            continue
        s = svc.setdefault(l["Service_ID"], {"name": l["Service_Name"], "unit": l["Unit"],
                                             "qty": 0.0, "amount": 0.0})
        s["qty"] += float(l["Quantity"])
        s["amount"] += float(l["Sub_Total"])
    services = sorted(svc.values(), key=lambda s: s["amount"], reverse=True)
    max_amt = services[0]["amount"] if services else 0
    for s in services:
        s["pct"] = round(s["amount"] / max_amt * 100) if max_amt else 0

    # ---- ลูกค้าที่ใช้บริการบ่อย Top 5 ----
    cust = {}
    for o in valid:
        c = cust.setdefault(o["Customer_ID"], {"name": o["Customer_Name"], "bills": 0, "amount": 0.0})
        c["bills"] += 1
        c["amount"] += float(o["Total"])
    customers = sorted(cust.values(), key=lambda c: (c["bills"], c["amount"]), reverse=True)[:5]

    range_label = dict(REPORT_RANGES)[range_key]
    if start_date:
        period_text = f"{start_date.strftime('%d/%m/%Y')} – {today.strftime('%d/%m/%Y')}"
    else:
        period_text = "ตั้งแต่เริ่มใช้ระบบ"

    return render_template(
        "owner_reports.html",
        cards=cards, bars=bars, services=services, customers=customers,
        range_key=range_key, range_label=range_label, period_text=period_text,
        ranges=REPORT_RANGES, has_data=bool(pays), by_month=by_month
    )

# ---------------- จัดการบริการ / ราคา ----------------

def generate_next_service_id(cursor):
    cursor.execute("SELECT Service_ID FROM Service_Type")
    max_num = 0
    for row in cursor.fetchall():
        m = re.search(r"(\d+)$", row["Service_ID"])
        if m:
            max_num = max(max_num, int(m.group(1)))
    return f"S{max_num + 1:02d}"


@app.route("/owner/services")
@login_required
def owner_services():
    conn = get_connection()
    cursor = conn.cursor(dictionary=True, buffered=True)
    cursor.execute("""
        SELECT sv.Service_ID, sv.Service_name , sv.Unit, sv.Price_Per_Unit,
               (SELECT COUNT(*) FROM Order_Detail od WHERE od.Service_ID = sv.Service_ID) AS Used
        FROM Service_Type sv
        ORDER BY sv.Service_ID
    """)
    services = cursor.fetchall()
    conn.close()
    return render_template("owner_services.html", services=services)


@app.route("/owner/services/add", methods=["GET", "POST"])
@login_required
def owner_service_add():
    error = None
    form = {"name": "", "unit": "", "price": ""}
    if request.method == "POST":
        form["name"] = request.form.get("name", "").strip()
        form["unit"] = request.form.get("unit", "").strip()
        form["price"] = request.form.get("price", "").strip()
        try:
            price = float(form["price"])
        except ValueError:
            price = -1
        if not form["name"] or not form["unit"]:
            error = "กรุณากรอกชื่อบริการและหน่วย"
        elif price < 0:
            error = "ราคาต้องเป็นตัวเลขที่ไม่ติดลบ"
        else:
            conn = get_connection()
            cursor = conn.cursor(dictionary=True, buffered=True)
            new_id = generate_next_service_id(cursor)
            cursor2 = conn.cursor()
            cursor2.execute(
                "INSERT INTO Service_Type (Service_ID, Service_name, Unit, Price_Per_Unit) VALUES (%s,%s,%s,%s)",
                (new_id, form["name"], form["unit"], price)
            )
            conn.commit()
            conn.close()
            flash(f"เพิ่มบริการ {form['name']} แล้ว", "success")
            return redirect(url_for("owner_services"))
    return render_template("service_form.html", mode="add", form=form, error=error)


@app.route("/owner/services/edit/<service_id>", methods=["GET", "POST"])
@login_required
def owner_service_edit(service_id):
    conn = get_connection()
    cursor = conn.cursor(dictionary=True, buffered=True)
    cursor.execute(
        "SELECT Service_ID, Service_name , Unit, Price_Per_Unit FROM Service_Type WHERE Service_ID = %s",
        (service_id,)
    )
    row = cursor.fetchone()
    if not row:
        conn.close()
        flash("ไม่พบบริการนี้", "error")
        return redirect(url_for("owner_services"))

    error = None
    form = {"name": row["Service_name"], "unit": row["Unit"], "price": str(row["Price_Per_Unit"])}
    if request.method == "POST":
        form["name"] = request.form.get("name", "").strip()
        form["unit"] = request.form.get("unit", "").strip()
        form["price"] = request.form.get("price", "").strip()
        try:
            price = float(form["price"])
        except ValueError:
            price = -1
        if not form["name"] or not form["unit"]:
            error = "กรุณากรอกชื่อบริการและหน่วย"
        elif price < 0:
            error = "ราคาต้องเป็นตัวเลขที่ไม่ติดลบ"
        else:
            cursor2 = conn.cursor()
            cursor2.execute(
                "UPDATE Service_Type SET Service_name=%s, Unit=%s, Price_Per_Unit=%s WHERE Service_ID=%s",
                (form["name"], form["unit"], price, service_id)
            )
            conn.commit()
            conn.close()
            flash(f"แก้ไขบริการ {form['name']} แล้ว", "success")
            return redirect(url_for("owner_services"))
    conn.close()
    return render_template("service_form.html", mode="edit", form=form, error=error)


@app.route("/owner/services/delete/<service_id>", methods=["POST"])
@login_required
def owner_service_delete(service_id):
    conn = get_connection()
    cursor = conn.cursor(dictionary=True, buffered=True)
    cursor.execute("SELECT COUNT(*) AS n FROM Order_Detail WHERE Service_ID = %s", (service_id,))
    if cursor.fetchone()["n"] > 0:
        flash("บริการนี้เคยถูกใช้ในออเดอร์แล้ว ลบไม่ได้ (แก้ชื่อหรือราคาแทนได้)", "error")
    else:
        cursor2 = conn.cursor()
        cursor2.execute("DELETE FROM Service_Type WHERE Service_ID = %s", (service_id,))
        conn.commit()
        flash("ลบบริการแล้ว", "success")
    conn.close()
    return redirect(url_for("owner_services"))

@app.route("/owner/status")
@login_required
def owner_status():
    conn = get_connection()
    cursor = conn.cursor(dictionary=True, buffered=True)
    cursor.execute("""
        SELECT lo.Order_ID,
               CONCAT(c.Name, IF(c.House_Number IS NULL OR c.House_Number = '', '',
                      CONCAT(' (บ้าน ', c.House_Number, ')'))) AS Customer_Name,
               lo.Due_Time,
               (SELECT so.Status_Name FROM Status s
                JOIN Status_Order so ON s.Status_ID = so.Status_ID
                WHERE s.Order_ID = lo.Order_ID ORDER BY s.Track_ID DESC LIMIT 1) AS latest_status,
               (SELECT s.Updated_At FROM Status s
                WHERE s.Order_ID = lo.Order_ID AND s.Note IS NULL
                ORDER BY s.Track_ID DESC LIMIT 1) AS Status_Time
        FROM Laundry_Order lo
        JOIN Customer c ON lo.Customer_ID = c.Customer_ID
        ORDER BY lo.Dropoff_Time DESC, lo.Order_ID DESC
    """)
    orders = cursor.fetchall()
    cursor.execute("SELECT * FROM Status_Order ORDER BY Status_ID")
    status_options = cursor.fetchall()
    conn.close()
    orders, pg = paginate(orders, request.args.get("page"))
    return render_template("owner_status.html", orders=orders,
                           status_options=status_options, pg=pg)


@app.route("/owner/status/update/<order_id>", methods=["POST"])
@login_required
def owner_status_update(order_id):
    status_id = request.form.get("status_id")
    if status_id:
        conn = get_connection()
        cursor = conn.cursor(dictionary=True, buffered=True)
        cursor.execute(
            "SELECT Status_ID FROM Status WHERE Order_ID = %s ORDER BY Track_ID DESC LIMIT 1",
            (order_id,)
        )
        last = cursor.fetchone()
        if last and last["Status_ID"] == status_id:
            flash("สถานะนี้เป็นสถานะล่าสุดอยู่แล้ว", "error")
        else:
            cursor2 = conn.cursor()
            cursor2.execute(
                "INSERT INTO Status (Order_ID, Status_ID) VALUES (%s, %s)",
                (order_id, status_id)
            )
            conn.commit()
            flash(f"อัปเดตสถานะบิล {order_id} แล้ว", "success")
        conn.close()
    return back_to("owner_status")

QUEUE_FLOW = ["ST01", "ST02", "ST03", "ST04"]
NEXT_STATUS = {"ST01": "ST02", "ST02": "ST03", "ST03": "ST04", "ST04": "ST05"}


@app.route("/owner/queue")
@login_required
def owner_queue():
    conn = get_connection()
    cursor = conn.cursor(dictionary=True, buffered=True)
    cursor.execute("""
        SELECT lo.Order_ID, lo.Due_Time, CONCAT(c.Name, IF(c.House_Number IS NULL OR c.House_Number = '', '', CONCAT(' (บ้าน ', c.House_Number, ')'))) AS Customer_Name, c.House_Number,
               (SELECT s.Status_ID FROM Status s
                WHERE s.Order_ID = lo.Order_ID
                ORDER BY s.Track_ID DESC LIMIT 1) AS Status_ID,
               (SELECT s.Updated_At FROM Status s
                WHERE s.Order_ID = lo.Order_ID AND s.Note IS NULL
                ORDER BY s.Track_ID DESC LIMIT 1) AS Status_Time,
               (SELECT COUNT(*) FROM Payment p WHERE p.Order_ID = lo.Order_ID) AS Paid,
               (SELECT COALESCE(SUM(od.Sub_Total), 0) FROM Order_Detail od
                WHERE od.Order_ID = lo.Order_ID) AS Total,
               (SELECT COUNT(*) FROM Order_Detail od
                WHERE od.Order_ID = lo.Order_ID) AS Item_Count
        FROM Laundry_Order lo
        JOIN Customer c ON lo.Customer_ID = c.Customer_ID
    """)
    rows = cursor.fetchall()
    cursor.execute("SELECT Status_ID, Status_Name FROM Status_Order")
    names = {r["Status_ID"]: r["Status_Name"] for r in cursor.fetchall()}
    conn.close()

    now = datetime.now()
    columns = [{"id": sid, "name": names.get(sid, sid), "orders": []} for sid in QUEUE_FLOW]
    col_by_id = {c["id"]: c for c in columns}
    total_count = overdue_count = today_count = 0

    rows.sort(key=lambda r: r["Due_Time"])  # ใกล้ครบกำหนดก่อน
    for r in rows:
        sid = r["Status_ID"]
        if sid not in col_by_id:  # ข้ามบิลที่เสร็จสิ้นหรือยกเลิกแล้ว
            continue
        due = r["Due_Time"]
        r["overdue"] = due < now
        r["due_today"] = (not r["overdue"]) and due.date() == now.date()
        if r["overdue"]:
            r["due_text"] = "เลยกำหนด " + format_duration(now - due)
            overdue_count += 1
        else:
            r["due_text"] = "อีก " + format_duration(due - now)
            if r["due_today"]:
                today_count += 1
        r["in_status"] = format_duration(now - r["Status_Time"]) if r["Status_Time"] else None
        nxt = NEXT_STATUS.get(sid)
        r["next_id"] = nxt
        r["next_name"] = names.get(nxt, "")
        col_by_id[sid]["orders"].append(r)
        total_count += 1

    return render_template(
        "owner_queue.html",
        columns=columns, total_count=total_count,
        overdue_count=overdue_count, today_count=today_count
    )


@app.route("/owner/queue/next/<order_id>", methods=["POST"])
@login_required
def owner_queue_next(order_id):
    from_status = request.form.get("from_status")
    conn = get_connection()
    cursor = conn.cursor(dictionary=True, buffered=True)
    cursor.execute(
        "SELECT Status_ID FROM Status WHERE Order_ID = %s ORDER BY Track_ID DESC LIMIT 1",
        (order_id,)
    )
    last = cursor.fetchone()

    if not last:
        flash("ไม่พบบิลนี้", "error")
    elif last["Status_ID"] != from_status:
        flash(f"บิล {order_id} ถูกเปลี่ยนสถานะไปแล้ว กรุณาตรวจสอบก่อนกดอีกครั้ง", "error")
    elif last["Status_ID"] not in NEXT_STATUS:
        flash("บิลนี้ไม่มีขั้นถัดไปแล้ว", "error")
    else:
        nxt = NEXT_STATUS[last["Status_ID"]]
        cursor.execute("SELECT Status_Name FROM Status_Order WHERE Status_ID = %s", (nxt,))
        nm = cursor.fetchone()
        cursor2 = conn.cursor()
        cursor2.execute(
            "INSERT INTO Status (Order_ID, Status_ID) VALUES (%s, %s)", (order_id, nxt)
        )
        conn.commit()
        flash(f"บิล {order_id} → {nm['Status_Name'] if nm else nxt}", "success")

    conn.close()
    return redirect(url_for("owner_queue"))

@app.route("/owner/payments")
@login_required
def owner_payments():
    conn = get_connection()
    cursor = conn.cursor(dictionary=True, buffered=True)
    cursor.execute("""
        SELECT lo.Order_ID,
               CONCAT(c.Name, IF(c.House_Number IS NULL OR c.House_Number = '', '',
                      CONCAT(' (บ้าน ', c.House_Number, ')'))) AS Customer_Name,
               COALESCE((SELECT SUM(od.Sub_Total) FROM Order_Detail od
                         WHERE od.Order_ID = lo.Order_ID), 0) AS Total,
               (SELECT s.Status_ID FROM Status s
                WHERE s.Order_ID = lo.Order_ID
                ORDER BY s.Track_ID DESC LIMIT 1) AS Status_ID,
               p.Payment_ID, p.Paid_At, p.Discount_Amount, p.Earned_Points, p.Points_Used
        FROM Laundry_Order lo
        JOIN Customer c ON lo.Customer_ID = c.Customer_ID
        LEFT JOIN Payment p ON p.Order_ID = lo.Order_ID
        ORDER BY lo.Dropoff_Time DESC, lo.Order_ID DESC
    """)
    orders = cursor.fetchall()
    conn.close()

    # บิลที่ต้องชำระขึ้นก่อน ส่วนบิลที่ชำระแล้วหรือยกเลิกไว้ท้ายตาราง
    orders.sort(key=lambda o: 1 if (o["Payment_ID"] or o["Status_ID"] == "ST06") else 0)
    orders, pg = paginate(orders, request.args.get("page"))
    return render_template("owner_payments.html", orders=orders, pg=pg)


@app.route("/owner/payments/pay/<order_id>", methods=["GET", "POST"])
@login_required
def owner_payment_pay(order_id):
    conn = get_connection()
    cursor = conn.cursor(dictionary=True)

    # บิลที่จ่ายแล้ว ไม่ให้จ่ายซ้ำ
    cursor.execute("SELECT 1 FROM Payment WHERE Order_ID = %s", (order_id,))
    if cursor.fetchone():
        conn.close()
        return redirect(url_for("owner_payments"))
    
    # บิลที่ยกเลิกแล้ว ไม่ให้ชำระเงิน
    cursor.execute(
        "SELECT Status_ID FROM Status WHERE Order_ID = %s ORDER BY Track_ID DESC LIMIT 1",
        (order_id,)
    )
    last = cursor.fetchone()
    if last and last["Status_ID"] == "ST06":
        conn.close()
        flash("บิลนี้ถูกยกเลิกแล้ว ชำระเงินไม่ได้", "error")
        return redirect(url_for("owner_payments"))

    cursor.execute("""
        SELECT lo.Order_ID, lo.Customer_ID, c.Name, c.House_Number, c.Point_Balance
        FROM Laundry_Order lo
        JOIN Customer c ON lo.Customer_ID = c.Customer_ID
        WHERE lo.Order_ID = %s
    """, (order_id,))
    order = cursor.fetchone()
    if not order:
        conn.close()
        return redirect(url_for("owner_payments"))

    cursor.execute("""
        SELECT st.Service_name, od.Quantity, st.Unit, od.Sub_Total
        FROM Order_Detail od
        JOIN Service_Type st ON od.Service_ID = st.Service_ID
        WHERE od.Order_ID = %s
    """, (order_id,))
    items = cursor.fetchall()
    total = sum(float(i["Sub_Total"]) for i in items)

    error = None
    if request.method == "POST":
        try:
            points_used = int(request.form.get("points_used") or 0)
        except ValueError:
            points_used = -1

        if not items:
            error = "บิลนี้ไม่มีรายการบริการ"
        elif points_used < 0:
            error = "จำนวนแต้มไม่ถูกต้อง"
        elif points_used > order["Point_Balance"]:
            error = "แต้มสะสมของลูกค้าไม่พอ"
        elif points_used * POINT_VALUE > total:
            error = "ส่วนลดมากกว่ายอดรวมของบิล"
        else:
            discount = points_used * POINT_VALUE
            net = total - discount
            earned = int(net // BAHT_PER_POINT)
            payment_id = generate_next_payment_id(cursor)

            cursor2 = conn.cursor()
            cursor2.execute(
                """INSERT INTO Payment
                   (Payment_ID, Order_ID, Total_Price, Discount_Amount, Earned_Points, Points_Used, Paid_At)
                   VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                (payment_id, order_id, total, discount, earned, points_used, datetime.now())
            )
            cursor2.execute(
                "UPDATE Customer SET Point_Balance = Point_Balance - %s + %s WHERE Customer_ID = %s",
                (points_used, earned, order["Customer_ID"])
            )
            conn.commit()
            conn.close()
            return redirect(url_for("owner_payments"))

    conn.close()
    return render_template(
        "payment_form.html",
        order=order, items=items, total=total, error=error,
        point_value=POINT_VALUE, baht_per_point=BAHT_PER_POINT
    )

@app.route("/owner/logout")
def owner_logout():
    session.pop("logged_in", None)
    return redirect(url_for("index"))


if __name__ == "__main__":
    app.run(debug=True)