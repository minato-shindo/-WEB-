from flask import Flask, render_template, request, redirect, url_for, flash, session
import MySQLdb
import MySQLdb.cursors
from datetime import date, timedelta


from werkzeug.security import generate_password_hash, check_password_hash
import secrets

import json
from urllib.parse import quote

from functools import wraps
from flask import abort



app = Flask(__name__)
app.secret_key = "dev-secret-key" 
# いまはローカル開発なので固定でOK
app.permanent_session_lifetime = timedelta(minutes=60)


from flask import jsonify  # ← 既存importに追加してもOK

@app.route("/debug")
def debug():
    # セッションの中身をJSONで見える化
    return jsonify({
        "user_id": session.get("user_id"),
        "name": session.get("name"),
        "email": session.get("email"),
        "admin": session.get("admin"),
        "all_session": {k: session.get(k) for k in session.keys()},
    })



# ====== DB接続（あなたの環境に固定）======
DB_HOST = "localhost"
DB_USER = "root"
DB_PASSWORD = "NewPass123!"
DB_NAME = "zemi"


def get_conn():
    return MySQLdb.connect(
        host=DB_HOST,
        user=DB_USER,
        passwd=DB_PASSWORD,
        db=DB_NAME,
        charset="utf8mb4",
        cursorclass=MySQLdb.cursors.DictCursor,
    )

def build_quickchart_url(habit_name, unit, rows):
    if not rows:
        return None

    rows = list(reversed(rows))  # 古い→新しい順

    labels = [str(r["log_date"]) for r in rows]
    data = [float(r["value"]) if r["value"] is not None else 0 for r in rows]

    title = habit_name if not unit else f"{habit_name}（単位: {unit}）"

    chart_config = {
        "type": "line",
        "data": {
            "labels": labels,
            "datasets": [
                {"label": title, "data": data, "fill": False, "tension": 0.2}
            ],
        },
        "options": {
            "plugins": {
                "legend": {"display": True},
                "title": {"display": True, "text": title},
            }
        },
    }

    c = quote(json.dumps(chart_config, ensure_ascii=False))
    return f"https://quickchart.io/chart?c={c}&w=700&h=300&devicePixelRatio=2"


    def login_required(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if "user_id" not in session:
                return redirect(url_for("login"))
            return view(*args, **kwargs)
        return wrapped


def admin_required(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        # 未ログインならログインへ
        if "user_id" not in session:
            return redirect(url_for("login"))
        # 管理者でないなら403
        if int(session.get("admin", 0)) != 1:
            abort(403)
        return f(*args, **kwargs)
    return wrapper



@app.route("/admin")
@admin_required
def admin():
    return render_template("admin.html")




@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "GET":
        return render_template("register.html")

    name = request.form.get("name", "").strip()
    email = request.form.get("email", "").strip()
    passwd = request.form.get("passwd", "")

    if not name or not email or not passwd:
        return render_template("register.html", msg="未入力の項目があります")

    pw_hash = generate_password_hash(passwd)

    conn = get_conn()
    cur = conn.cursor()

    cur.execute("SELECT id FROM users WHERE email=%s;", (email,))
    row = cur.fetchone()
    if row is not None:
        cur.close()
        conn.close()
        return render_template("register.html", msg="そのメールアドレスは既に登録されています")

    cur.execute(
        "INSERT INTO users (name, email, password_hash) VALUES (%s, %s, %s);",
        (name, email, pw_hash)
    )
    conn.commit()

    user_id = cur.lastrowid  # AUTO_INCREMENT のid
    cur.close()
    conn.close()

    session.permanent = True
    session["user_id"] = user_id
    session["name"] = name
    session["email"] = email
    session["admin"] = 0

    return redirect(url_for("index"))


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "GET":
        session.clear()
        return render_template("login.html")

    email = request.form.get("email", "").strip()
    passwd = request.form.get("passwd", "")

    conn = get_conn()
    cur = conn.cursor()
    cur.execute(
        "SELECT id, name, email, password_hash, admin FROM users WHERE email=%s;",
        (email,)
    )
    row = cur.fetchone()
    cur.close()
    conn.close()

    if row is None:
        return render_template("login.html", msg="メールアドレスが違います")

    if check_password_hash(row["password_hash"], passwd):
        session.permanent = True
        session["user_id"] = row["id"]
        session["name"] = row["name"]
        session["email"] = row["email"]
        session["admin"] = int(row["admin"]) if row["admin"] is not None else 0 
        return redirect(url_for("index"))
    else:
        return render_template("login.html", msg="パスワードが違います")


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if "user_id" not in session:
            return redirect(url_for("login"))
        return view(*args, **kwargs)
    return wrapped



# ====== ルート：トップ（習慣一覧）======
@app.route("/")
@login_required
def index():

    conn = get_conn()
    cur = conn.cursor()
    cur.execute("SELECT id, name, created_at FROM habits ORDER BY id DESC;")
    habits = cur.fetchall()
    cur.close()
    conn.close()
    return render_template("index.html", habits=habits)


# ====== ルート：習慣追加（GETでフォーム、POSTで保存）======
@app.route("/habit/new", methods=["GET", "POST"])
def new_habit():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        if not name:
            flash("習慣名を入力してください。")
            return redirect(url_for("new_habit"))

        conn = get_conn()
        cur = conn.cursor()
        unit = request.form.get("unit", "").strip() or None

        cur.execute("INSERT INTO habits (name, unit) VALUES (%s, %s);", (name, unit))

        conn.commit()
        cur.close()
        conn.close()

        flash("習慣を追加しました。")
        return redirect(url_for("index"))

    return render_template("new_habit.html")


# ====== ルート：今日の記録を保存（INSERT or UPDATE）======
# ====== ルート：習慣ページ（今日の記録 + 過去ログ表示 + グラフ）======
@app.route("/habit/<int:habit_id>")
def habit_page(habit_id: int):
    today = date.today()

    conn = get_conn()
    cur = conn.cursor()

    # 習慣（unitも取る）
    cur.execute("SELECT id, name, unit FROM habits WHERE id=%s;", (habit_id,))
    habit = cur.fetchone()
    if habit is None:
        cur.close()
        conn.close()
        return "その習慣は存在しません", 404

    # 今日のログ（value込み）
    cur.execute(
        "SELECT achieved, value, note FROM logs WHERE habit_id=%s AND log_date=%s;",
        (habit_id, today),
    )
    today_log = cur.fetchone()

    # 過去ログ（削除用に id も取る）
    cur.execute(
    "SELECT id, log_date, achieved, value, note FROM logs WHERE habit_id=%s ORDER BY log_date DESC LIMIT 30;",
    (habit_id,),
    )
    logs = cur.fetchall()

    # グラフ用（直近14件の value）
    cur.execute(
        "SELECT log_date, value FROM logs WHERE habit_id=%s ORDER BY log_date DESC LIMIT 14;",
        (habit_id,),
    )
    chart_rows = cur.fetchall()

    cur.close()
    conn.close()

    # build_quickchart_url を使う（関数が app.py に存在している前提）
    chart_url = build_quickchart_url(habit["name"], habit.get("unit"), chart_rows)

    return render_template(
        "habit.html",
        habit=habit,
        today=today,
        today_log=today_log,
        logs=logs,
        chart_url=chart_url,
    )


# ====== ルート：記録1行削除 ======
@app.route("/habit/<int:habit_id>/log/<int:log_id>/delete", methods=["POST"])
def delete_log(habit_id: int, log_id: int):
    conn = get_conn()
    cur = conn.cursor()
    cur.execute("DELETE FROM logs WHERE id=%s AND habit_id=%s;", (log_id, habit_id))
    conn.commit()
    cur.close()
    conn.close()

    flash("記録を削除しました。")
    return redirect(url_for("habit_page", habit_id=habit_id))


# ====== ルート：習慣削除（習慣＋関連ログ全部）======
@app.route("/habit/<int:habit_id>/delete", methods=["POST"])
def delete_habit(habit_id: int):
    conn = get_conn()
    cur = conn.cursor()
    cur.execute("DELETE FROM habits WHERE id=%s;", (habit_id,))
    conn.commit()
    cur.close()
    conn.close()

    flash("習慣を削除しました。（記録も全て削除）")
    return redirect(url_for("index"))


# ====== ルート：今日の記録を保存（INSERT or UPDATE）======
@app.route("/habit/<int:habit_id>/save", methods=["POST"])
def save_log(habit_id: int):
    today = date.today()

    achieved = 1 if request.form.get("achieved") == "on" else 0
    note = request.form.get("note", "").strip()

    # 回数/量（空ならNone）
    value_raw = request.form.get("value", "").strip()
    if value_raw == "":
        value = None
    else:
        try:
            value = float(value_raw)
        except ValueError:
            flash("回数/量は数字で入力してください。")
            return redirect(url_for("habit_page", habit_id=habit_id))

    conn = get_conn()
    cur = conn.cursor()
    cur.execute(
        """
        INSERT INTO logs (habit_id, log_date, achieved, value, note)
        VALUES (%s, %s, %s, %s, %s)
        ON DUPLICATE KEY UPDATE
            achieved=VALUES(achieved),
            value=VALUES(value),
            note=VALUES(note);
        """,
        (habit_id, today, achieved, value, note),
    )
    conn.commit()
    cur.close()
    conn.close()

    flash("今日の記録を保存しました。")
    return redirect(url_for("habit_page", habit_id=habit_id))



if __name__ == "__main__":
    # まずローカル（http://127.0.0.1:5000）
    app.run(debug=True)
