# ------------------------------------------------------------
# 푸드트럭 주문 서비스 API 서버 (Flask + MySQL)
# ------------------------------------------------------------

# 웹 서버를 만드는 도구(Flask)를 불러온다
from flask import Flask, request, jsonify
# 404 같은 일반적인 HTTP 오류를 구분하기 위한 도구를 불러온다
from werkzeug.exceptions import HTTPException
# MySQL에 접속하는 도구를 불러온다
import pymysql
# 조회 결과를 사전(dict) 모양으로 받기 위한 도구를 불러온다
import pymysql.cursors
# 환경변수(서버 설정값)를 읽기 위한 도구를 불러온다
import os
# 잠깐 기다리기(sleep) 위한 도구를 불러온다
import time
# 지금 이 서버의 이름(호스트명)을 알아내기 위한 도구를 불러온다
import socket
# 겹치지 않는 임의의 문자열(결제용 토큰)을 만들기 위한 도구를 불러온다
import uuid
# 관리자 키를 안전하게 비교하기 위한 도구를 불러온다
import hmac
# 날짜와 시간을 다루기 위한 도구를 불러온다
from datetime import datetime, timedelta, timezone

# Flask 앱(웹 서버 본체)을 만든다
app = Flask(__name__)
# 한글이 \uXXXX 로 바뀌지 않고 그대로 나오게 한다
app.json.ensure_ascii = False

# DB 주소를 환경변수에서 읽는다 (없으면 localhost)
DB_HOST = os.environ.get("DB_HOST", "localhost")
# DB 포트 번호를 환경변수에서 읽는다 (없으면 3306)
DB_PORT = int(os.environ.get("DB_PORT", "3306"))
# DB 사용자 이름을 환경변수에서 읽는다
DB_USER = os.environ.get("DB_USER", "admin")
# DB 비밀번호를 환경변수에서 읽는다
DB_PASSWORD = os.environ.get("DB_PASSWORD", "")
# 사용할 데이터베이스 이름을 환경변수에서 읽는다
DB_NAME = os.environ.get("DB_NAME", "foodtruck")
# 운영자 화면에 들어갈 때 쓰는 관리자 키를 환경변수에서 읽는다
ADMIN_KEY = os.environ.get("ADMIN_KEY", "admin1234")
# 트럭 이름을 환경변수에서 읽는다
TRUCK_NAME = os.environ.get("TRUCK_NAME", "달려라 푸드트럭")

# 지금은 트럭이 한 대라서 트럭 번호를 1로 고정한다 (나중에 트럭이 늘면 이 값만 바꾸면 된다)
TRUCK_ID = 1
# 한국 시간(UTC+9)을 나타내는 값을 만든다 (서버가 어느 리전에 있어도 한국 날짜로 계산하기 위해)
KST = timezone(timedelta(hours=9))
# 이 서버(컨테이너)의 이름을 기억해 둔다 (ALB가 어느 서버로 보냈는지 확인용)
SERVER_NAME = socket.gethostname()

# 주문 상태 코드를 화면에 보여줄 한글로 바꾸는 표
STATUS_LABELS = {
    # 손님이 주문만 하고 아직 결제를 안 한 상태
    "PENDING_PAYMENT": "결제 대기",
    # 결제가 끝나서 주문이 들어온 상태
    "RECEIVED": "접수",
    # 운영자가 조리를 시작한 상태
    "COOKING": "조리중",
    # 조리가 끝나서 음식을 받아가면 되는 상태
    "DONE": "완료",
    # 운영자가 주문을 취소한 상태
    "CANCELED": "취소",
    # 결제 전에 손님이 취소했거나 품절·영업 종료로 결제가 막힌 상태
    "PAYMENT_CANCELED": "결제 취소",
}

# 결제 수단 코드를 한글로 바꾸는 표
PAYMENT_LABELS = {
    # 현장에서 휴대용 POS 단말기로 카드 결제
    "CARD": "카드(현장 POS)",
    # 현장에서 계좌이체 확인
    "TRANSFER": "계좌이체(현장)",
    # 손님 휴대폰에서 모바일 결제 (이번 과제에서는 모의 결제)
    "MOBILE_PAY": "모바일 결제",
}

# 주문 경로 코드를 한글로 바꾸는 표
CHANNEL_LABELS = {
    # 운영자가 트럭 앞에서 직접 받은 주문
    "ONSITE": "현장",
    # 손님이 휴대폰으로 넣은 주문
    "MOBILE": "모바일",
}

# 운영자가 바꿀 수 있는 상태 흐름 (현재 상태 -> 바꿀 수 있는 다음 상태 목록)
ALLOWED_NEXT_STATUS = {
    # 접수된 주문은 조리 시작 또는 취소만 가능
    "RECEIVED": ["COOKING", "CANCELED"],
    # 조리중인 주문은 완료 또는 취소만 가능
    "COOKING": ["DONE", "CANCELED"],
}

# 한 메뉴를 한 번에 주문할 수 있는 최대 수량
MAX_QTY_PER_MENU = 20

# 처음 실행할 때 만들 테이블들의 SQL 목록
SCHEMA_SQL = [
    # 트럭 정보 테이블 (지금은 1대지만 여러 대로 늘어날 것을 대비)
    """
    CREATE TABLE IF NOT EXISTS trucks (
        id INT PRIMARY KEY,
        name VARCHAR(100) NOT NULL,
        created_at DATETIME NOT NULL
    ) DEFAULT CHARSET = utf8mb4
    """,
    # 메뉴 테이블 (sold_out이 1이면 품절)
    """
    CREATE TABLE IF NOT EXISTS menus (
        id INT AUTO_INCREMENT PRIMARY KEY,
        truck_id INT NOT NULL,
        name VARCHAR(100) NOT NULL,
        price INT NOT NULL,
        sold_out TINYINT NOT NULL DEFAULT 0,
        sort_order INT NOT NULL DEFAULT 0
    ) DEFAULT CHARSET = utf8mb4
    """,
    # 영업일 테이블 (last_order_no에 그날 마지막으로 발급한 주문번호를 저장)
    """
    CREATE TABLE IF NOT EXISTS business_days (
        id INT AUTO_INCREMENT PRIMARY KEY,
        truck_id INT NOT NULL,
        biz_date DATE NOT NULL,
        is_open TINYINT NOT NULL DEFAULT 0,
        opened_at DATETIME NULL,
        closed_at DATETIME NULL,
        last_order_no INT NOT NULL DEFAULT 0,
        UNIQUE KEY uq_truck_date (truck_id, biz_date)
    ) DEFAULT CHARSET = utf8mb4
    """,
    # 주문 테이블 (같은 영업일 안에서 주문번호가 겹치지 않도록 UNIQUE를 건다)
    """
    CREATE TABLE IF NOT EXISTS orders (
        id INT AUTO_INCREMENT PRIMARY KEY,
        truck_id INT NOT NULL,
        business_day_id INT NOT NULL,
        order_no INT NULL,
        token CHAR(32) NOT NULL,
        channel VARCHAR(10) NOT NULL,
        status VARCHAR(20) NOT NULL,
        payment_method VARCHAR(20) NULL,
        payment_status VARCHAR(10) NOT NULL,
        total_price INT NOT NULL,
        created_at DATETIME NOT NULL,
        paid_at DATETIME NULL,
        cooking_at DATETIME NULL,
        done_at DATETIME NULL,
        canceled_at DATETIME NULL,
        UNIQUE KEY uq_day_no (business_day_id, order_no),
        UNIQUE KEY uq_token (token)
    ) DEFAULT CHARSET = utf8mb4
    """,
    # 주문 상세 테이블 (주문 당시 메뉴 이름과 가격을 복사해 둬서 나중에 메뉴가 바뀌어도 내역이 유지된다)
    """
    CREATE TABLE IF NOT EXISTS order_items (
        id INT AUTO_INCREMENT PRIMARY KEY,
        order_id INT NOT NULL,
        menu_id INT NOT NULL,
        menu_name VARCHAR(100) NOT NULL,
        unit_price INT NOT NULL,
        qty INT NOT NULL,
        KEY idx_order (order_id)
    ) DEFAULT CHARSET = utf8mb4
    """,
]

# 처음 실행할 때 넣을 기본 메뉴 (이름, 가격, 정렬 순서)
SEED_MENUS = [
    ("닭꼬치", 4000, 1),
    ("떡볶이", 5000, 2),
    ("어묵탕", 3000, 3),
    ("수제 레몬에이드", 3500, 4),
]


# 지금 한국 시간을 구하는 함수 (DB에는 시간대 정보 없이 저장한다)
def now_kst():
    # 한국 시간으로 현재 시각을 구한다
    current = datetime.now(KST)
    # 시간대 정보를 떼고 돌려준다
    return current.replace(tzinfo=None)


# DB에 새로 접속하는 함수
def get_conn():
    # 환경변수에 적힌 값으로 MySQL에 접속한다
    conn = pymysql.connect(
        # DB 주소
        host=DB_HOST,
        # DB 포트
        port=DB_PORT,
        # DB 사용자
        user=DB_USER,
        # DB 비밀번호
        password=DB_PASSWORD,
        # 사용할 데이터베이스
        database=DB_NAME,
        # 한글이 깨지지 않도록 utf8mb4 사용
        charset="utf8mb4",
        # 결과를 사전(dict) 모양으로 받는다
        cursorclass=pymysql.cursors.DictCursor,
        # 자동 저장을 끄고 commit 할 때만 저장한다 (트랜잭션)
        autocommit=False,
        # 접속이 5초 넘게 걸리면 포기한다
        connect_timeout=5,
    )
    # 접속한 연결을 돌려준다
    return conn


# 실패 응답을 만드는 함수
def error_response(message, status_code):
    # 실패 여부와 메시지를 JSON으로 만든다
    body = {"ok": False, "message": message}
    # JSON과 HTTP 상태 코드를 같이 돌려준다
    return jsonify(body), status_code


# 날짜·시간 값을 글자로 바꾸는 함수 (없으면 None 그대로)
def time_text(value):
    # 값이 없으면 None을 돌려준다
    if value is None:
        return None
    # 값이 있으면 "2026-12-15 10:30:00" 모양의 글자로 바꾼다
    return value.strftime("%Y-%m-%d %H:%M:%S")


# 관리자 키가 맞는지 검사하는 함수 (틀리면 실패 응답, 맞으면 None)
def check_admin():
    # 요청 헤더에서 관리자 키를 꺼낸다
    given_key = request.headers.get("X-Admin-Key", "")
    # 저장된 관리자 키와 안전한 방식으로 비교한다
    if hmac.compare_digest(given_key, ADMIN_KEY):
        # 맞으면 None을 돌려준다
        return None
    # 틀리면 401(인증 실패) 응답을 돌려준다
    return error_response("관리자 키가 올바르지 않아요.", 401)


# 서버가 켜질 때 테이블을 만들고 기본 메뉴를 넣는 함수
def init_db():
    # 접속 시도 횟수를 센다
    tries = 0
    # DB가 아직 준비 중일 수 있으니 접속될 때까지 반복한다
    while True:
        # 접속을 시도한다
        try:
            # DB에 접속한다
            conn = get_conn()
            # 접속에 성공하면 반복을 멈춘다
            break
        # 접속에 실패하면
        except Exception as exc:
            # 시도 횟수를 1 늘린다
            tries = tries + 1
            # 실패 내용을 로그에 남긴다
            print("DB 접속 대기 중 (" + str(tries) + "회): " + str(exc), flush=True)
            # 30번(약 1분) 넘게 실패하면 포기하고 오류를 낸다
            if tries >= 30:
                raise
            # 2초 기다렸다가 다시 시도한다
            time.sleep(2)
    # SQL을 실행할 커서를 만든다
    cur = conn.cursor()
    # 작업 중 오류가 나도 연결을 꼭 닫기 위해 try를 쓴다
    try:
        # 여러 서버(또는 워커)가 동시에 초기화하지 않도록 DB 잠금을 건다
        cur.execute("SELECT GET_LOCK('foodtruck_init', 30) AS got")
        # 테이블 생성 SQL을 하나씩 실행한다
        for sql in SCHEMA_SQL:
            # 테이블이 없을 때만 만든다
            cur.execute(sql)
        # 트럭 정보가 없으면 1번 트럭을 넣는다
        cur.execute(
            "INSERT IGNORE INTO trucks (id, name, created_at) VALUES (%s, %s, %s)",
            (TRUCK_ID, TRUCK_NAME, now_kst()),
        )
        # 이 트럭의 메뉴 개수를 센다
        cur.execute("SELECT COUNT(*) AS cnt FROM menus WHERE truck_id = %s", (TRUCK_ID,))
        # 센 결과를 꺼낸다
        menu_count = cur.fetchone()["cnt"]
        # 메뉴가 하나도 없으면 기본 메뉴를 넣는다
        if menu_count == 0:
            # 기본 메뉴를 하나씩 넣는다
            for seed in SEED_MENUS:
                # 메뉴 한 개를 넣는다
                cur.execute(
                    "INSERT INTO menus (truck_id, name, price, sold_out, sort_order) VALUES (%s, %s, %s, 0, %s)",
                    (TRUCK_ID, seed[0], seed[1], seed[2]),
                )
        # 지금까지 한 작업을 저장한다
        conn.commit()
        # 초기화 잠금을 푼다
        cur.execute("SELECT RELEASE_LOCK('foodtruck_init') AS released")
        # 초기화가 끝났다고 로그에 남긴다
        print("DB 초기화 완료 (서버: " + SERVER_NAME + ")", flush=True)
    # 성공하든 실패하든 마지막에 실행한다
    finally:
        # 커서를 닫는다
        cur.close()
        # 연결을 닫는다
        conn.close()


# 지금 영업 중인 영업일을 찾는 함수 (lock이 True면 그 줄을 잠근다)
def find_open_day(cur, lock):
    # 이 트럭에서 영업 중인 가장 최근 영업일을 찾는 SQL
    sql = "SELECT * FROM business_days WHERE truck_id = %s AND is_open = 1 ORDER BY id DESC LIMIT 1"
    # 잠금이 필요하면 FOR UPDATE를 붙인다 (다른 요청이 동시에 번호를 못 바꾸게)
    if lock:
        sql = sql + " FOR UPDATE"
    # SQL을 실행한다
    cur.execute(sql, (TRUCK_ID,))
    # 찾은 영업일(없으면 None)을 돌려준다
    return cur.fetchone()


# 가장 최근 영업일을 찾는 함수 (영업 종료 후에도 주문 조회가 되도록)
def find_latest_day(cur):
    # 이 트럭의 가장 최근 영업일을 찾는다
    cur.execute(
        "SELECT * FROM business_days WHERE truck_id = %s ORDER BY id DESC LIMIT 1",
        (TRUCK_ID,),
    )
    # 찾은 영업일(없으면 None)을 돌려준다
    return cur.fetchone()


# 주문 하나의 상세 메뉴 목록을 가져오는 함수
def load_items(cur, order_id):
    # 주문 번호(id)에 해당하는 메뉴 줄을 가져온다
    cur.execute(
        "SELECT menu_id, menu_name, unit_price, qty FROM order_items WHERE order_id = %s ORDER BY id",
        (order_id,),
    )
    # 가져온 줄 목록을 돌려준다
    return cur.fetchall()


# DB의 주문 한 줄을 화면에 보낼 모양으로 바꾸는 함수
def order_to_dict(order, items):
    # 결과를 담을 사전을 만든다
    result = {}
    # 주문 고유 id
    result["id"] = order["id"]
    # 주문번호 (결제 전이면 None)
    result["order_no"] = order["order_no"]
    # 주문 경로 코드
    result["channel"] = order["channel"]
    # 주문 경로 한글
    result["channel_label"] = CHANNEL_LABELS.get(order["channel"], order["channel"])
    # 주문 상태 코드
    result["status"] = order["status"]
    # 주문 상태 한글
    result["status_label"] = STATUS_LABELS.get(order["status"], order["status"])
    # 결제 수단 코드
    result["payment_method"] = order["payment_method"]
    # 결제 수단 한글 (없으면 빈 글자)
    result["payment_label"] = PAYMENT_LABELS.get(order["payment_method"], "")
    # 결제 상태 (UNPAID / PAID)
    result["payment_status"] = order["payment_status"]
    # 총 금액
    result["total_price"] = order["total_price"]
    # 주문 만든 시각
    result["created_at"] = time_text(order["created_at"])
    # 결제(접수) 시각
    result["paid_at"] = time_text(order["paid_at"])
    # 조리 시작 시각
    result["cooking_at"] = time_text(order["cooking_at"])
    # 완료 시각
    result["done_at"] = time_text(order["done_at"])
    # 취소 시각
    result["canceled_at"] = time_text(order["canceled_at"])
    # 상세 메뉴 목록
    result["items"] = items
    # 완성된 사전을 돌려준다
    return result


# 요청으로 받은 메뉴 목록을 검사하고 주문 줄로 정리하는 함수
# 돌려주는 값: (주문 줄 목록, 총 금액, 오류 메시지, 오류 코드)
def build_order_lines(cur, raw_items):
    # 메뉴 목록이 리스트가 아니거나 비어 있으면 거부한다
    if not isinstance(raw_items, list) or len(raw_items) == 0:
        return None, 0, "주문할 메뉴를 하나 이상 담아 주세요.", 400
    # 메뉴 번호별 수량을 모을 사전 (같은 메뉴가 두 번 오면 합친다)
    qty_by_menu = {}
    # 메뉴 순서를 기억할 리스트
    menu_order = []
    # 받은 메뉴를 하나씩 확인한다
    for raw in raw_items:
        # 한 줄이 사전 모양이 아니면 거부한다
        if not isinstance(raw, dict):
            return None, 0, "주문 형식이 올바르지 않아요.", 400
        # 메뉴 번호와 수량을 숫자로 바꿔 본다
        try:
            # 메뉴 번호를 정수로 바꾼다
            menu_id = int(raw.get("menu_id"))
            # 수량을 정수로 바꾼다
            qty = int(raw.get("qty"))
        # 숫자로 바꿀 수 없으면
        except (TypeError, ValueError):
            # 거부한다
            return None, 0, "메뉴 번호와 수량은 숫자여야 해요.", 400
        # 수량이 1보다 작으면 거부한다
        if qty < 1:
            return None, 0, "수량은 1개 이상이어야 해요.", 400
        # 이 메뉴가 처음 나오면 순서 목록에 넣고 0개로 시작한다
        if menu_id not in qty_by_menu:
            menu_order.append(menu_id)
            qty_by_menu[menu_id] = 0
        # 수량을 더한다
        qty_by_menu[menu_id] = qty_by_menu[menu_id] + qty
        # 한 메뉴 수량이 최대치를 넘으면 거부한다
        if qty_by_menu[menu_id] > MAX_QTY_PER_MENU:
            return None, 0, "한 메뉴는 최대 " + str(MAX_QTY_PER_MENU) + "개까지 주문할 수 있어요.", 400
    # 정리된 주문 줄을 담을 리스트
    lines = []
    # 총 금액
    total = 0
    # 메뉴를 하나씩 DB에서 확인한다
    for menu_id in menu_order:
        # 이 트럭의 해당 메뉴를 찾는다
        cur.execute(
            "SELECT id, name, price, sold_out FROM menus WHERE id = %s AND truck_id = %s",
            (menu_id, TRUCK_ID),
        )
        # 찾은 메뉴를 꺼낸다
        menu = cur.fetchone()
        # 메뉴가 없으면 거부한다
        if menu is None:
            return None, 0, "없는 메뉴가 포함되어 있어요.", 400
        # 메뉴가 품절이면 거부한다 (화면을 열어둔 사이에 품절된 경우)
        if menu["sold_out"] == 1:
            return None, 0, "'" + menu["name"] + "'은(는) 품절되어 주문할 수 없어요.", 409
        # 주문 줄 하나를 만든다
        line = {
            # 메뉴 번호
            "menu_id": menu["id"],
            # 주문 당시 메뉴 이름
            "menu_name": menu["name"],
            # 주문 당시 가격
            "unit_price": menu["price"],
            # 수량
            "qty": qty_by_menu[menu_id],
        }
        # 주문 줄 목록에 넣는다
        lines.append(line)
        # 총 금액에 (가격 x 수량)을 더한다
        total = total + menu["price"] * qty_by_menu[menu_id]
    # 정리된 결과를 돌려준다 (오류 없음)
    return lines, total, None, 0


# 주문과 주문 상세를 DB에 넣는 함수 (새 주문의 id를 돌려준다)
def insert_order(cur, day_id, order_no, channel, status, payment_method, payment_status, lines, total, paid_at):
    # 결제용 임의 토큰을 만든다 (주문 id를 추측해서 남의 주문을 결제하지 못하게)
    token = uuid.uuid4().hex
    # 지금 시각을 구한다
    created = now_kst()
    # 주문 한 줄을 넣는다
    cur.execute(
        "INSERT INTO orders (truck_id, business_day_id, order_no, token, channel, status, "
        "payment_method, payment_status, total_price, created_at, paid_at) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
        (TRUCK_ID, day_id, order_no, token, channel, status, payment_method, payment_status, total, created, paid_at),
    )
    # 방금 넣은 주문의 id를 가져온다
    order_id = cur.lastrowid
    # 주문 상세 줄을 하나씩 넣는다
    for line in lines:
        # 상세 한 줄을 넣는다
        cur.execute(
            "INSERT INTO order_items (order_id, menu_id, menu_name, unit_price, qty) VALUES (%s, %s, %s, %s, %s)",
            (order_id, line["menu_id"], line["menu_name"], line["unit_price"], line["qty"]),
        )
    # 새 주문 id와 토큰을 돌려준다
    return order_id, token


# 영업일 줄을 잠근 상태에서 다음 주문번호를 발급하는 함수
def next_order_no(cur, day):
    # 마지막 번호에 1을 더한다
    new_no = day["last_order_no"] + 1
    # 영업일 줄에 새 마지막 번호를 저장한다
    cur.execute("UPDATE business_days SET last_order_no = %s WHERE id = %s", (new_no, day["id"]))
    # 새 번호를 돌려준다
    return new_no


# 처리 중 예상 못 한 오류가 나면 JSON으로 알려주는 함수
@app.errorhandler(Exception)
def handle_unexpected_error(exc):
    # 없는 주소(404)처럼 정상적인 HTTP 오류면 그 코드 그대로 돌려준다
    if isinstance(exc, HTTPException):
        return error_response(exc.description, exc.code)
    # 오류 내용을 로그에 남긴다
    print("서버 오류: " + repr(exc), flush=True)
    # 500 오류 응답을 돌려준다
    return error_response("서버에서 오류가 발생했어요. 잠시 후 다시 시도해 주세요.", 500)


# ============================================================
# 공통 API
# ============================================================

# 서버와 DB가 살아 있는지 확인하는 API (ALB 헬스체크가 사용)
@app.route("/api/health", methods=["GET"])
def health():
    # DB 접속을 시도한다
    try:
        # DB에 접속한다
        conn = get_conn()
        # 커서를 만든다
        cur = conn.cursor()
        # 아주 간단한 쿼리를 보낸다
        cur.execute("SELECT 1 AS one")
        # 결과를 받는다
        cur.fetchone()
        # 커서를 닫는다
        cur.close()
        # 연결을 닫는다
        conn.close()
    # DB에 접속하지 못하면
    except Exception as exc:
        # 503(서비스 불가)로 응답해서 ALB가 이 서버를 빼게 한다
        return jsonify({"status": "error", "db": str(exc), "server": SERVER_NAME}), 503
    # 정상이면 ok와 서버 이름을 돌려준다
    return jsonify({"status": "ok", "db": "ok", "server": SERVER_NAME})


# 가게(트럭) 상태를 알려주는 API
@app.route("/api/store", methods=["GET"])
def store_info():
    # DB에 접속한다
    conn = get_conn()
    # 커서를 만든다
    cur = conn.cursor()
    # 마지막에 연결을 꼭 닫기 위해 try를 쓴다
    try:
        # 영업 중인 영업일을 찾는다
        day = find_open_day(cur, False)
        # 영업 중이면 True, 아니면 False
        is_open = False
        # 영업일이 있으면 영업 중이다
        if day is not None:
            is_open = True
        # 결과를 돌려준다
        return jsonify({"ok": True, "truck_name": TRUCK_NAME, "is_open": is_open, "server": SERVER_NAME})
    # 성공하든 실패하든 마지막에 실행한다
    finally:
        # 커서를 닫는다
        cur.close()
        # 연결을 닫는다
        conn.close()


# 메뉴 목록 API (손님·운영자 모두 사용)
@app.route("/api/menus", methods=["GET"])
def list_menus():
    # DB에 접속한다
    conn = get_conn()
    # 커서를 만든다
    cur = conn.cursor()
    # 마지막에 연결을 꼭 닫기 위해 try를 쓴다
    try:
        # 이 트럭의 메뉴를 정렬 순서대로 가져온다
        cur.execute(
            "SELECT id, name, price, sold_out FROM menus WHERE truck_id = %s ORDER BY sort_order, id",
            (TRUCK_ID,),
        )
        # 가져온 메뉴 줄들
        rows = cur.fetchall()
        # 화면에 보낼 메뉴 목록
        menus = []
        # 메뉴를 하나씩 바꾼다
        for row in rows:
            # 품절 여부를 True/False로 바꾼다
            sold_out = False
            # DB 값이 1이면 품절
            if row["sold_out"] == 1:
                sold_out = True
            # 메뉴 하나를 목록에 넣는다
            menus.append({"id": row["id"], "name": row["name"], "price": row["price"], "sold_out": sold_out})
        # 메뉴 목록을 돌려준다
        return jsonify({"ok": True, "menus": menus})
    # 성공하든 실패하든 마지막에 실행한다
    finally:
        # 커서를 닫는다
        cur.close()
        # 연결을 닫는다
        conn.close()


# ============================================================
# 손님(모바일) API
# ============================================================

# 손님이 모바일로 주문을 만드는 API (이 단계에서는 결제 대기 상태, 주문번호 없음)
@app.route("/api/orders", methods=["POST"])
def create_mobile_order():
    # 요청 본문(JSON)을 읽는다
    body = request.get_json(silent=True)
    # 본문이 없으면 빈 사전으로 둔다
    if body is None:
        body = {}
    # DB에 접속한다
    conn = get_conn()
    # 커서를 만든다
    cur = conn.cursor()
    # 오류가 나면 되돌리고, 마지막에 연결을 닫기 위해 try를 쓴다
    try:
        # 영업 중인 영업일을 찾는다
        day = find_open_day(cur, False)
        # 영업 중이 아니면 거부한다
        if day is None:
            return error_response("지금은 영업 시간이 아니라 주문할 수 없어요.", 409)
        # 메뉴 목록을 검사하고 정리한다
        lines, total, message, code = build_order_lines(cur, body.get("items"))
        # 검사에서 문제가 있으면 거부한다
        if message is not None:
            return error_response(message, code)
        # 결제 대기 상태로 주문을 넣는다 (주문번호는 결제 승인 때 발급)
        order_id, token = insert_order(
            cur, day["id"], None, "MOBILE", "PENDING_PAYMENT", "MOBILE_PAY", "UNPAID", lines, total, None
        )
        # 저장한다
        conn.commit()
        # 결제 화면에서 쓸 토큰과 금액을 돌려준다
        return jsonify({"ok": True, "token": token, "total_price": total}), 201
    # 처리 중 오류가 나면
    except Exception:
        # 하던 작업을 되돌린다
        conn.rollback()
        # 오류를 다시 던져서 공통 오류 처리로 보낸다
        raise
    # 성공하든 실패하든 마지막에 실행한다
    finally:
        # 커서를 닫는다
        cur.close()
        # 연결을 닫는다
        conn.close()


# 결제 화면에서 주문 내용을 보여주는 API (토큰으로 조회)
@app.route("/api/orders/token/<token>", methods=["GET"])
def get_order_by_token(token):
    # DB에 접속한다
    conn = get_conn()
    # 커서를 만든다
    cur = conn.cursor()
    # 마지막에 연결을 꼭 닫기 위해 try를 쓴다
    try:
        # 토큰으로 주문을 찾는다
        cur.execute("SELECT * FROM orders WHERE token = %s", (token,))
        # 찾은 주문을 꺼낸다
        order = cur.fetchone()
        # 주문이 없으면 404
        if order is None:
            return error_response("주문을 찾을 수 없어요.", 404)
        # 상세 메뉴를 가져온다
        items = load_items(cur, order["id"])
        # 주문 정보를 돌려준다
        return jsonify({"ok": True, "order": order_to_dict(order, items)})
    # 성공하든 실패하든 마지막에 실행한다
    finally:
        # 커서를 닫는다
        cur.close()
        # 연결을 닫는다
        conn.close()


# 모의 결제 승인 API: 결제가 승인되어야 주문번호가 발급되고 '접수'로 넘어간다
@app.route("/api/orders/token/<token>/pay", methods=["POST"])
def pay_order(token):
    # 요청 본문(JSON)을 읽는다
    body = request.get_json(silent=True)
    # 본문이 없으면 빈 사전으로 둔다
    if body is None:
        body = {}
    # 결제 승인 여부를 읽는다 (모의 결제: True면 승인, False면 거절)
    approve = body.get("approve", True)
    # DB에 접속한다
    conn = get_conn()
    # 커서를 만든다
    cur = conn.cursor()
    # 오류가 나면 되돌리고, 마지막에 연결을 닫기 위해 try를 쓴다
    try:
        # 주문을 찾고 잠근다 (같은 주문을 두 번 결제하지 못하게)
        cur.execute("SELECT * FROM orders WHERE token = %s FOR UPDATE", (token,))
        # 찾은 주문을 꺼낸다
        order = cur.fetchone()
        # 주문이 없으면 404
        if order is None:
            conn.rollback()
            return error_response("주문을 찾을 수 없어요.", 404)
        # 이미 결제된 주문이면 다시 결제하지 않는다
        if order["payment_status"] == "PAID":
            conn.rollback()
            return error_response("이미 결제된 주문이에요. 주문번호는 " + str(order["order_no"]) + "번이에요.", 409)
        # 결제 대기 상태가 아니면(이미 취소 등) 거부한다
        if order["status"] != "PENDING_PAYMENT":
            conn.rollback()
            return error_response("취소된 주문이라 결제할 수 없어요. 다시 주문해 주세요.", 409)
        # 결제가 거절되면 상태는 그대로 두고 실패를 알린다 (다시 시도 가능)
        if approve is not True:
            conn.rollback()
            return error_response("결제가 승인되지 않았어요. 다시 시도해 주세요.", 402)
        # 주문이 속한 영업일을 잠근다 (주문번호를 동시에 두 개 발급하지 않도록)
        cur.execute("SELECT * FROM business_days WHERE id = %s FOR UPDATE", (order["business_day_id"],))
        # 영업일을 꺼낸다
        day = cur.fetchone()
        # 그 사이 영업이 끝났으면 주문을 결제 취소로 바꾸고 거부한다
        if day is None or day["is_open"] != 1:
            # 결제 취소 상태로 바꾼다
            cur.execute(
                "UPDATE orders SET status = 'PAYMENT_CANCELED', canceled_at = %s WHERE id = %s",
                (now_kst(), order["id"]),
            )
            # 저장한다
            conn.commit()
            # 거부한다
            return error_response("영업이 종료되어 결제할 수 없어요.", 409)
        # 결제 직전에 품절 여부를 다시 확인한다
        items = load_items(cur, order["id"])
        # 품절된 메뉴 이름을 모을 리스트
        sold_out_names = []
        # 주문한 메뉴를 하나씩 확인한다
        for item in items:
            # 메뉴의 현재 품절 여부를 가져온다
            cur.execute("SELECT sold_out FROM menus WHERE id = %s", (item["menu_id"],))
            # 가져온 메뉴
            menu = cur.fetchone()
            # 메뉴가 없어졌거나 품절이면 이름을 모은다
            if menu is None or menu["sold_out"] == 1:
                sold_out_names.append(item["menu_name"])
        # 품절된 메뉴가 있으면 결제 취소로 바꾸고 거부한다
        if len(sold_out_names) > 0:
            # 결제 취소 상태로 바꾼다
            cur.execute(
                "UPDATE orders SET status = 'PAYMENT_CANCELED', canceled_at = %s WHERE id = %s",
                (now_kst(), order["id"]),
            )
            # 저장한다
            conn.commit()
            # 품절 메뉴 이름을 알려주며 거부한다
            return error_response("결제 전에 품절된 메뉴가 있어요: " + ", ".join(sold_out_names) + ". 다시 주문해 주세요.", 409)
        # 새 주문번호를 발급한다
        new_no = next_order_no(cur, day)
        # 지금 시각
        paid_time = now_kst()
        # 주문을 결제 완료 + 접수 상태로 바꾸고 번호를 붙인다
        cur.execute(
            "UPDATE orders SET order_no = %s, status = 'RECEIVED', payment_status = 'PAID', paid_at = %s WHERE id = %s",
            (new_no, paid_time, order["id"]),
        )
        # 저장한다
        conn.commit()
        # 바뀐 주문을 다시 읽는다
        cur.execute("SELECT * FROM orders WHERE id = %s", (order["id"],))
        # 다시 읽은 주문
        updated = cur.fetchone()
        # 결제 결과와 주문 정보를 돌려준다
        return jsonify({"ok": True, "order": order_to_dict(updated, items)})
    # 처리 중 오류가 나면
    except Exception:
        # 하던 작업을 되돌린다
        conn.rollback()
        # 오류를 다시 던진다
        raise
    # 성공하든 실패하든 마지막에 실행한다
    finally:
        # 커서를 닫는다
        cur.close()
        # 연결을 닫는다
        conn.close()


# 손님이 결제 전에 주문을 취소하는 API
@app.route("/api/orders/token/<token>/cancel", methods=["POST"])
def cancel_pending_order(token):
    # DB에 접속한다
    conn = get_conn()
    # 커서를 만든다
    cur = conn.cursor()
    # 오류가 나면 되돌리고, 마지막에 연결을 닫기 위해 try를 쓴다
    try:
        # 결제 대기 상태인 주문만 결제 취소로 바꾼다
        cur.execute(
            "UPDATE orders SET status = 'PAYMENT_CANCELED', canceled_at = %s WHERE token = %s AND status = 'PENDING_PAYMENT'",
            (now_kst(), token),
        )
        # 바뀐 줄 수를 확인한다
        changed = cur.rowcount
        # 저장한다
        conn.commit()
        # 바뀐 줄이 없으면 취소할 수 없는 주문이다
        if changed == 0:
            return error_response("결제 대기 중인 주문만 취소할 수 있어요.", 409)
        # 성공을 알린다
        return jsonify({"ok": True})
    # 처리 중 오류가 나면
    except Exception:
        # 하던 작업을 되돌린다
        conn.rollback()
        # 오류를 다시 던진다
        raise
    # 성공하든 실패하든 마지막에 실행한다
    finally:
        # 커서를 닫는다
        cur.close()
        # 연결을 닫는다
        conn.close()


# 손님이 주문번호로 상태를 조회하는 API (가장 최근 영업일 기준)
@app.route("/api/orders/no/<int:order_no>", methods=["GET"])
def get_order_by_no(order_no):
    # DB에 접속한다
    conn = get_conn()
    # 커서를 만든다
    cur = conn.cursor()
    # 마지막에 연결을 꼭 닫기 위해 try를 쓴다
    try:
        # 가장 최근 영업일을 찾는다
        day = find_latest_day(cur)
        # 영업일이 없으면 주문도 없다
        if day is None:
            return error_response(str(order_no) + "번 주문을 찾을 수 없어요.", 404)
        # 그 영업일에서 주문번호로 주문을 찾는다
        cur.execute(
            "SELECT * FROM orders WHERE business_day_id = %s AND order_no = %s",
            (day["id"], order_no),
        )
        # 찾은 주문
        order = cur.fetchone()
        # 없으면 404
        if order is None:
            return error_response(str(order_no) + "번 주문을 찾을 수 없어요. 번호를 다시 확인해 주세요.", 404)
        # 내 앞에 기다리는 주문 수를 센다 (접수·조리중이면서 번호가 더 작은 주문)
        cur.execute(
            "SELECT COUNT(*) AS cnt FROM orders WHERE business_day_id = %s AND order_no < %s "
            "AND status IN ('RECEIVED', 'COOKING')",
            (day["id"], order_no),
        )
        # 센 결과
        ahead = cur.fetchone()["cnt"]
        # 상세 메뉴를 가져온다
        items = load_items(cur, order["id"])
        # 주문 정보를 사전으로 바꾼다
        result = order_to_dict(order, items)
        # 앞 대기 수를 넣는다
        result["waiting_ahead"] = ahead
        # 영업일 날짜를 넣는다
        result["biz_date"] = day["biz_date"].strftime("%Y-%m-%d")
        # 결과를 돌려준다
        return jsonify({"ok": True, "order": result})
    # 성공하든 실패하든 마지막에 실행한다
    finally:
        # 커서를 닫는다
        cur.close()
        # 연결을 닫는다
        conn.close()


# ============================================================
# 운영자 API (모두 관리자 키 필요)
# ============================================================

# 관리자 키가 맞는지만 확인하는 API (운영자 화면 로그인용)
@app.route("/api/admin/check", methods=["GET"])
def admin_check():
    # 관리자 키를 검사한다
    denied = check_admin()
    # 틀리면 실패 응답을 돌려준다
    if denied is not None:
        return denied
    # 맞으면 성공을 돌려준다
    return jsonify({"ok": True, "server": SERVER_NAME})


# 영업 상태를 확인하는 API
@app.route("/api/admin/day", methods=["GET"])
def admin_day_status():
    # 관리자 키를 검사한다
    denied = check_admin()
    # 틀리면 실패 응답을 돌려준다
    if denied is not None:
        return denied
    # DB에 접속한다
    conn = get_conn()
    # 커서를 만든다
    cur = conn.cursor()
    # 마지막에 연결을 꼭 닫기 위해 try를 쓴다
    try:
        # 영업 중인 영업일을 찾는다
        day = find_open_day(cur, False)
        # 영업 중이 아니면
        if day is None:
            return jsonify({"ok": True, "is_open": False})
        # 영업 중이면 날짜와 시작 시각을 돌려준다
        return jsonify({
            "ok": True,
            "is_open": True,
            "biz_date": day["biz_date"].strftime("%Y-%m-%d"),
            "opened_at": time_text(day["opened_at"]),
            "last_order_no": day["last_order_no"],
        })
    # 성공하든 실패하든 마지막에 실행한다
    finally:
        # 커서를 닫는다
        cur.close()
        # 연결을 닫는다
        conn.close()


# 영업 시작 API
@app.route("/api/admin/day/open", methods=["POST"])
def admin_open_day():
    # 관리자 키를 검사한다
    denied = check_admin()
    # 틀리면 실패 응답을 돌려준다
    if denied is not None:
        return denied
    # DB에 접속한다
    conn = get_conn()
    # 커서를 만든다
    cur = conn.cursor()
    # 오류가 나면 되돌리고, 마지막에 연결을 닫기 위해 try를 쓴다
    try:
        # 이미 영업 중인지 확인한다
        day = find_open_day(cur, True)
        # 이미 영업 중이면 그대로 알려준다
        if day is not None:
            conn.rollback()
            return jsonify({"ok": True, "message": "이미 영업 중이에요.", "biz_date": day["biz_date"].strftime("%Y-%m-%d")})
        # 오늘 한국 날짜를 구한다
        today = now_kst().date()
        # 오늘 영업일 줄이 없으면 만들고, 있으면 다시 연다 (주문번호는 이어서 발급)
        cur.execute(
            "INSERT INTO business_days (truck_id, biz_date, is_open, opened_at, last_order_no) "
            "VALUES (%s, %s, 1, %s, 0) "
            "ON DUPLICATE KEY UPDATE is_open = 1, closed_at = NULL",
            (TRUCK_ID, today, now_kst()),
        )
        # 저장한다
        conn.commit()
        # 성공을 알린다
        return jsonify({"ok": True, "message": "영업을 시작했어요.", "biz_date": today.strftime("%Y-%m-%d")})
    # 처리 중 오류가 나면
    except Exception:
        # 하던 작업을 되돌린다
        conn.rollback()
        # 오류를 다시 던진다
        raise
    # 성공하든 실패하든 마지막에 실행한다
    finally:
        # 커서를 닫는다
        cur.close()
        # 연결을 닫는다
        conn.close()


# 영업 종료 API
@app.route("/api/admin/day/close", methods=["POST"])
def admin_close_day():
    # 관리자 키를 검사한다
    denied = check_admin()
    # 틀리면 실패 응답을 돌려준다
    if denied is not None:
        return denied
    # DB에 접속한다
    conn = get_conn()
    # 커서를 만든다
    cur = conn.cursor()
    # 오류가 나면 되돌리고, 마지막에 연결을 닫기 위해 try를 쓴다
    try:
        # 영업 중인 영업일을 잠그고 찾는다
        day = find_open_day(cur, True)
        # 영업 중이 아니면 알려준다
        if day is None:
            conn.rollback()
            return error_response("영업 중이 아니에요.", 409)
        # 영업 종료로 바꾼다
        cur.execute(
            "UPDATE business_days SET is_open = 0, closed_at = %s WHERE id = %s",
            (now_kst(), day["id"]),
        )
        # 아직 결제하지 않은 모바일 주문은 결제 취소로 정리한다
        cur.execute(
            "UPDATE orders SET status = 'PAYMENT_CANCELED', canceled_at = %s "
            "WHERE business_day_id = %s AND status = 'PENDING_PAYMENT'",
            (now_kst(), day["id"]),
        )
        # 저장한다
        conn.commit()
        # 성공을 알린다
        return jsonify({"ok": True, "message": "영업을 종료했어요.", "biz_date": day["biz_date"].strftime("%Y-%m-%d")})
    # 처리 중 오류가 나면
    except Exception:
        # 하던 작업을 되돌린다
        conn.rollback()
        # 오류를 다시 던진다
        raise
    # 성공하든 실패하든 마지막에 실행한다
    finally:
        # 커서를 닫는다
        cur.close()
        # 연결을 닫는다
        conn.close()


# 운영자 주문 목록 API (현장·모바일 주문을 번호 순서대로 한 목록에)
@app.route("/api/admin/orders", methods=["GET"])
def admin_list_orders():
    # 관리자 키를 검사한다
    denied = check_admin()
    # 틀리면 실패 응답을 돌려준다
    if denied is not None:
        return denied
    # DB에 접속한다
    conn = get_conn()
    # 커서를 만든다
    cur = conn.cursor()
    # 마지막에 연결을 꼭 닫기 위해 try를 쓴다
    try:
        # 영업 중인 영업일을 먼저 찾는다
        day = find_open_day(cur, False)
        # 영업 중이 아니면 가장 최근 영업일을 보여준다
        if day is None:
            day = find_latest_day(cur)
        # 영업일이 아예 없으면 빈 목록
        if day is None:
            return jsonify({"ok": True, "biz_date": None, "orders": []})
        # 주문번호가 있는(=결제가 끝난) 주문을 번호 순서대로 가져온다
        cur.execute(
            "SELECT * FROM orders WHERE business_day_id = %s AND order_no IS NOT NULL ORDER BY order_no",
            (day["id"],),
        )
        # 가져온 주문들
        rows = cur.fetchall()
        # 화면에 보낼 주문 목록
        orders = []
        # 주문을 하나씩 바꾼다
        for row in rows:
            # 상세 메뉴를 가져온다
            items = load_items(cur, row["id"])
            # 목록에 넣는다
            orders.append(order_to_dict(row, items))
        # 결과를 돌려준다
        return jsonify({
            "ok": True,
            "biz_date": day["biz_date"].strftime("%Y-%m-%d"),
            "is_open": day["is_open"] == 1,
            "orders": orders,
            "server": SERVER_NAME,
        })
    # 성공하든 실패하든 마지막에 실행한다
    finally:
        # 커서를 닫는다
        cur.close()
        # 연결을 닫는다
        conn.close()


# 운영자가 현장 주문을 넣는 API (POS로 결제를 먼저 받았으니 바로 번호 발급 + 접수)
@app.route("/api/admin/orders", methods=["POST"])
def admin_create_onsite_order():
    # 관리자 키를 검사한다
    denied = check_admin()
    # 틀리면 실패 응답을 돌려준다
    if denied is not None:
        return denied
    # 요청 본문(JSON)을 읽는다
    body = request.get_json(silent=True)
    # 본문이 없으면 빈 사전으로 둔다
    if body is None:
        body = {}
    # 결제 수단을 읽는다
    payment_method = body.get("payment_method")
    # 현장 결제 수단은 카드 또는 계좌이체만 허용한다
    if payment_method != "CARD" and payment_method != "TRANSFER":
        return error_response("결제 수단(카드/계좌이체)을 선택해 주세요.", 400)
    # DB에 접속한다
    conn = get_conn()
    # 커서를 만든다
    cur = conn.cursor()
    # 오류가 나면 되돌리고, 마지막에 연결을 닫기 위해 try를 쓴다
    try:
        # 영업 중인 영업일을 잠그고 찾는다 (번호 발급을 위해)
        day = find_open_day(cur, True)
        # 영업 중이 아니면 거부한다
        if day is None:
            conn.rollback()
            return error_response("먼저 영업을 시작해 주세요.", 409)
        # 메뉴 목록을 검사하고 정리한다
        lines, total, message, code = build_order_lines(cur, body.get("items"))
        # 검사에서 문제가 있으면 거부한다
        if message is not None:
            conn.rollback()
            return error_response(message, code)
        # 새 주문번호를 발급한다
        new_no = next_order_no(cur, day)
        # 접수 + 결제완료 상태로 주문을 넣는다
        order_id, token = insert_order(
            cur, day["id"], new_no, "ONSITE", "RECEIVED", payment_method, "PAID", lines, total, now_kst()
        )
        # 저장한다
        conn.commit()
        # 방금 넣은 주문을 다시 읽는다
        cur.execute("SELECT * FROM orders WHERE id = %s", (order_id,))
        # 다시 읽은 주문
        order = cur.fetchone()
        # 주문 정보를 돌려준다
        return jsonify({"ok": True, "order": order_to_dict(order, lines)}), 201
    # 처리 중 오류가 나면
    except Exception:
        # 하던 작업을 되돌린다
        conn.rollback()
        # 오류를 다시 던진다
        raise
    # 성공하든 실패하든 마지막에 실행한다
    finally:
        # 커서를 닫는다
        cur.close()
        # 연결을 닫는다
        conn.close()


# 운영자가 주문 상태를 바꾸는 API (접수 -> 조리중 -> 완료, 또는 취소)
@app.route("/api/admin/orders/<int:order_id>/status", methods=["PATCH"])
def admin_change_status(order_id):
    # 관리자 키를 검사한다
    denied = check_admin()
    # 틀리면 실패 응답을 돌려준다
    if denied is not None:
        return denied
    # 요청 본문(JSON)을 읽는다
    body = request.get_json(silent=True)
    # 본문이 없으면 빈 사전으로 둔다
    if body is None:
        body = {}
    # 바꾸려는 상태를 읽는다
    new_status = body.get("status")
    # DB에 접속한다
    conn = get_conn()
    # 커서를 만든다
    cur = conn.cursor()
    # 오류가 나면 되돌리고, 마지막에 연결을 닫기 위해 try를 쓴다
    try:
        # 주문을 잠그고 찾는다 (두 사람이 동시에 바꾸지 못하게)
        cur.execute("SELECT * FROM orders WHERE id = %s AND truck_id = %s FOR UPDATE", (order_id, TRUCK_ID))
        # 찾은 주문
        order = cur.fetchone()
        # 없으면 404
        if order is None:
            conn.rollback()
            return error_response("주문을 찾을 수 없어요.", 404)
        # 지금 상태에서 갈 수 있는 다음 상태 목록을 가져온다
        allowed = ALLOWED_NEXT_STATUS.get(order["status"], [])
        # 바꾸려는 상태가 허용 목록에 없으면 거부한다 (거꾸로 가거나 건너뛰기 방지)
        if new_status not in allowed:
            conn.rollback()
            # 현재 상태 한글
            now_label = STATUS_LABELS.get(order["status"], order["status"])
            # 바꾸려는 상태 한글
            want_label = STATUS_LABELS.get(new_status, str(new_status))
            # 거부 메시지를 돌려준다
            return error_response("'" + now_label + "' 상태에서 '" + want_label + "'(으)로 바꿀 수 없어요.", 409)
        # 상태별로 기록할 시각 칸을 정한다
        time_column = "canceled_at"
        # 조리중이면 조리 시작 시각
        if new_status == "COOKING":
            time_column = "cooking_at"
        # 완료면 완료 시각
        if new_status == "DONE":
            time_column = "done_at"
        # 상태와 시각을 저장한다 (칸 이름은 위에서 정한 값만 들어간다)
        cur.execute(
            "UPDATE orders SET status = %s, " + time_column + " = %s WHERE id = %s",
            (new_status, now_kst(), order_id),
        )
        # 저장한다
        conn.commit()
        # 바뀐 주문을 다시 읽는다
        cur.execute("SELECT * FROM orders WHERE id = %s", (order_id,))
        # 다시 읽은 주문
        updated = cur.fetchone()
        # 상세 메뉴를 가져온다
        items = load_items(cur, order_id)
        # 결과를 돌려준다
        return jsonify({"ok": True, "order": order_to_dict(updated, items)})
    # 처리 중 오류가 나면
    except Exception:
        # 하던 작업을 되돌린다
        conn.rollback()
        # 오류를 다시 던진다
        raise
    # 성공하든 실패하든 마지막에 실행한다
    finally:
        # 커서를 닫는다
        cur.close()
        # 연결을 닫는다
        conn.close()


# 운영자가 메뉴 품절 여부를 바꾸는 API
@app.route("/api/admin/menus/<int:menu_id>", methods=["PATCH"])
def admin_update_menu(menu_id):
    # 관리자 키를 검사한다
    denied = check_admin()
    # 틀리면 실패 응답을 돌려준다
    if denied is not None:
        return denied
    # 요청 본문(JSON)을 읽는다
    body = request.get_json(silent=True)
    # 본문이 없으면 빈 사전으로 둔다
    if body is None:
        body = {}
    # 품절 여부를 읽는다
    sold_out = body.get("sold_out")
    # True/False가 아니면 거부한다
    if sold_out is not True and sold_out is not False:
        return error_response("sold_out 값은 true 또는 false 여야 해요.", 400)
    # DB에 저장할 숫자 (품절이면 1)
    sold_out_value = 0
    # 품절이면 1로 바꾼다
    if sold_out is True:
        sold_out_value = 1
    # DB에 접속한다
    conn = get_conn()
    # 커서를 만든다
    cur = conn.cursor()
    # 오류가 나면 되돌리고, 마지막에 연결을 닫기 위해 try를 쓴다
    try:
        # 메뉴가 있는지 확인한다
        cur.execute("SELECT id, name FROM menus WHERE id = %s AND truck_id = %s", (menu_id, TRUCK_ID))
        # 찾은 메뉴
        menu = cur.fetchone()
        # 없으면 404
        if menu is None:
            conn.rollback()
            return error_response("메뉴를 찾을 수 없어요.", 404)
        # 품절 여부를 저장한다
        cur.execute("UPDATE menus SET sold_out = %s WHERE id = %s", (sold_out_value, menu_id))
        # 저장한다
        conn.commit()
        # 결과를 돌려준다
        return jsonify({"ok": True, "id": menu_id, "name": menu["name"], "sold_out": sold_out})
    # 처리 중 오류가 나면
    except Exception:
        # 하던 작업을 되돌린다
        conn.rollback()
        # 오류를 다시 던진다
        raise
    # 성공하든 실패하든 마지막에 실행한다
    finally:
        # 커서를 닫는다
        cur.close()
        # 연결을 닫는다
        conn.close()


# 영업일 목록 API (내역 조회 화면에서 날짜를 고를 때 사용)
@app.route("/api/admin/days", methods=["GET"])
def admin_list_days():
    # 관리자 키를 검사한다
    denied = check_admin()
    # 틀리면 실패 응답을 돌려준다
    if denied is not None:
        return denied
    # DB에 접속한다
    conn = get_conn()
    # 커서를 만든다
    cur = conn.cursor()
    # 마지막에 연결을 꼭 닫기 위해 try를 쓴다
    try:
        # 영업일별 날짜와 받은 주문 수를 최근 날짜부터 가져온다
        cur.execute(
            "SELECT d.biz_date, d.is_open, COUNT(o.id) AS order_count "
            "FROM business_days d LEFT JOIN orders o "
            "ON o.business_day_id = d.id AND o.order_no IS NOT NULL "
            "WHERE d.truck_id = %s GROUP BY d.id, d.biz_date, d.is_open ORDER BY d.biz_date DESC",
            (TRUCK_ID,),
        )
        # 가져온 줄들
        rows = cur.fetchall()
        # 화면에 보낼 목록
        days = []
        # 하나씩 바꾼다
        for row in rows:
            # 목록에 넣는다
            days.append({
                "biz_date": row["biz_date"].strftime("%Y-%m-%d"),
                "is_open": row["is_open"] == 1,
                "order_count": row["order_count"],
            })
        # 결과를 돌려준다
        return jsonify({"ok": True, "days": days})
    # 성공하든 실패하든 마지막에 실행한다
    finally:
        # 커서를 닫는다
        cur.close()
        # 연결을 닫는다
        conn.close()


# 영업 종료 후 내역 조회 API (날짜별 주문, 최종 상태, 합계)
@app.route("/api/admin/history", methods=["GET"])
def admin_history():
    # 관리자 키를 검사한다
    denied = check_admin()
    # 틀리면 실패 응답을 돌려준다
    if denied is not None:
        return denied
    # 조회할 날짜를 읽는다 (예: 2026-12-15)
    date_text = request.args.get("date", "")
    # 날짜 형식이 맞는지 확인한다
    try:
        # 글자를 날짜로 바꾼다
        target_date = datetime.strptime(date_text, "%Y-%m-%d").date()
    # 바꿀 수 없으면
    except ValueError:
        # 거부한다
        return error_response("날짜를 YYYY-MM-DD 형식으로 보내 주세요.", 400)
    # DB에 접속한다
    conn = get_conn()
    # 커서를 만든다
    cur = conn.cursor()
    # 마지막에 연결을 꼭 닫기 위해 try를 쓴다
    try:
        # 그 날짜의 영업일을 찾는다
        cur.execute(
            "SELECT * FROM business_days WHERE truck_id = %s AND biz_date = %s",
            (TRUCK_ID, target_date),
        )
        # 찾은 영업일
        day = cur.fetchone()
        # 결과를 담을 사전
        result = {"ok": True, "biz_date": date_text, "orders": [], "summary": None}
        # 영업일이 없으면 빈 결과를 돌려준다
        if day is None:
            return jsonify(result)
        # 영업 정보를 넣는다
        result["opened_at"] = time_text(day["opened_at"])
        # 영업 종료 시각을 넣는다
        result["closed_at"] = time_text(day["closed_at"])
        # 영업 중인지 넣는다
        result["is_open"] = day["is_open"] == 1
        # 그날 받은(번호가 발급된) 주문을 번호 순서대로 가져온다
        cur.execute(
            "SELECT * FROM orders WHERE business_day_id = %s AND order_no IS NOT NULL ORDER BY order_no",
            (day["id"],),
        )
        # 가져온 주문들
        rows = cur.fetchall()
        # 상태별 개수
        status_count = {}
        # 결제 수단별 금액 (취소 제외)
        payment_sum = {}
        # 메뉴별 수량과 금액 (취소 제외)
        menu_sum = {}
        # 메뉴 순서를 기억할 리스트
        menu_order = []
        # 총 매출 (취소 제외)
        total_sales = 0
        # 주문을 하나씩 처리한다
        for row in rows:
            # 상세 메뉴를 가져온다
            items = load_items(cur, row["id"])
            # 주문 목록에 넣는다
            result["orders"].append(order_to_dict(row, items))
            # 상태 한글 이름
            label = STATUS_LABELS.get(row["status"], row["status"])
            # 이 상태가 처음이면 0부터 센다
            if label not in status_count:
                status_count[label] = 0
            # 상태 개수를 1 늘린다
            status_count[label] = status_count[label] + 1
            # 취소된 주문은 매출에서 뺀다
            if row["status"] == "CANCELED":
                continue
            # 총 매출에 더한다
            total_sales = total_sales + row["total_price"]
            # 결제 수단 한글 이름
            pay_label = PAYMENT_LABELS.get(row["payment_method"], "기타")
            # 이 결제 수단이 처음이면 0부터 더한다
            if pay_label not in payment_sum:
                payment_sum[pay_label] = 0
            # 결제 수단별 금액을 더한다
            payment_sum[pay_label] = payment_sum[pay_label] + row["total_price"]
            # 메뉴별로 더한다
            for item in items:
                # 메뉴 이름
                name = item["menu_name"]
                # 이 메뉴가 처음이면 0부터 시작한다
                if name not in menu_sum:
                    menu_order.append(name)
                    menu_sum[name] = {"qty": 0, "sales": 0}
                # 수량을 더한다
                menu_sum[name]["qty"] = menu_sum[name]["qty"] + item["qty"]
                # 금액을 더한다
                menu_sum[name]["sales"] = menu_sum[name]["sales"] + item["qty"] * item["unit_price"]
        # 메뉴별 합계를 목록으로 바꾼다
        menu_list = []
        # 메뉴 순서대로 넣는다
        for name in menu_order:
            # 한 줄을 넣는다
            menu_list.append({"name": name, "qty": menu_sum[name]["qty"], "sales": menu_sum[name]["sales"]})
        # 합계 정보를 넣는다
        result["summary"] = {
            "order_count": len(rows),
            "total_sales": total_sales,
            "status_count": status_count,
            "payment_sum": payment_sum,
            "menus": menu_list,
        }
        # 결과를 돌려준다
        return jsonify(result)
    # 성공하든 실패하든 마지막에 실행한다
    finally:
        # 커서를 닫는다
        cur.close()
        # 연결을 닫는다
        conn.close()


# 서버가 켜질 때 DB를 준비한다 (테이블 생성 + 기본 메뉴)
init_db()

# 이 파일을 직접 실행했을 때만 개발용 서버를 켠다 (실제 배포는 gunicorn 사용)
if __name__ == "__main__":
    # 5000번 포트로 서버를 켠다
    app.run(host="0.0.0.0", port=5000)
