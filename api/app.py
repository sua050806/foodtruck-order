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
# 예상 대기 시간을 올림(ceil) 계산하기 위한 도구를 불러온다
import math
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
# 진행 중(접수+조리중) 주문이 이 수 이상이면 모바일 주문을 자동으로 막는다 (없으면 15)
MAX_ACTIVE_ORDERS = int(os.environ.get("MAX_ACTIVE_ORDERS", "15"))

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
    # 손님이 음식을 받아 간 상태
    "PICKED_UP": "수령완료",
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
    # 현장에서 현금으로 받음 (거스름돈 계산)
    "CASH": "현금",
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
    # 완료된 주문은 손님이 받아 가면 수령완료로만 바꿀 수 있다
    "DONE": ["PICKED_UP"],
}

# 한 메뉴를 한 번에 주문할 수 있는 최대 수량
MAX_QTY_PER_MENU = 20

# 조리 기록이 없을 때 쓰는 기본 조리 시간(분)
DEFAULT_COOK_MINUTES = 5
# 평균 조리 시간을 낼 때 볼 최근 완료 주문 수
COOK_SAMPLE_SIZE = 10

# 이미 만들어진 테이블에 나중에 더한 칼럼 목록 (테이블 이름, 칼럼 이름, 칼럼 정의)
# init_db에서 칼럼이 없을 때만 ALTER TABLE로 추가한다
ADDED_COLUMNS = [
    # 메뉴 삭제 표시 (0이면 숨긴 메뉴, 지난 주문 내역을 지키려고 실제로 지우지 않는다)
    ("menus", "is_active", "TINYINT NOT NULL DEFAULT 1"),
    # 손님이 음식을 받아 간 시각
    ("orders", "picked_at", "DATETIME NULL"),
    # 현금 결제 때 받은 금액
    ("orders", "cash_received", "INT NULL"),
    # 현금 결제 때 돌려준 거스름돈
    ("orders", "cash_change", "INT NULL"),
    # 운영자가 모바일 주문을 일시 중지했는지 (1이면 중지)
    ("business_days", "mobile_paused", "TINYINT NOT NULL DEFAULT 0"),
]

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


# 칼럼이 없을 때만 테이블에 칼럼을 더하는 함수 (이미 있는 RDS 테이블을 지키면서 칼럼만 추가)
def add_column_if_missing(cur, table_name, column_name, definition):
    # 지금 데이터베이스에서 그 테이블에 그 칼럼이 있는지 센다
    cur.execute(
        "SELECT COUNT(*) AS cnt FROM information_schema.COLUMNS "
        "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s AND COLUMN_NAME = %s",
        (table_name, column_name),
    )
    # 센 결과를 꺼낸다
    found = cur.fetchone()["cnt"]
    # 이미 있으면 아무것도 하지 않는다
    if found > 0:
        return
    # 없으면 칼럼을 더한다 (이름과 정의는 코드에 적힌 고정 값만 들어간다)
    cur.execute("ALTER TABLE " + table_name + " ADD COLUMN " + column_name + " " + definition)
    # 칼럼을 더했다고 로그에 남긴다
    print("칼럼 추가: " + table_name + "." + column_name, flush=True)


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
        # 나중에 더한 칼럼을 하나씩 확인한다 (잠금 안이라 여러 서버가 동시에 ALTER하지 않는다)
        for added in ADDED_COLUMNS:
            # 칼럼이 없을 때만 더한다
            add_column_if_missing(cur, added[0], added[1], added[2])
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
    # 수령 시각
    result["picked_at"] = time_text(order.get("picked_at"))
    # 현금 결제 때 받은 금액 (현금이 아니면 None)
    result["cash_received"] = order.get("cash_received")
    # 현금 결제 때 거스름돈 (현금이 아니면 None)
    result["cash_change"] = order.get("cash_change")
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
            "SELECT id, name, price, sold_out, is_active FROM menus WHERE id = %s AND truck_id = %s",
            (menu_id, TRUCK_ID),
        )
        # 찾은 메뉴를 꺼낸다
        menu = cur.fetchone()
        # 메뉴가 없으면 거부한다
        if menu is None:
            return None, 0, "없는 메뉴가 포함되어 있어요.", 400
        # 삭제된(숨긴) 메뉴면 거부한다 (화면을 열어둔 사이에 삭제된 경우)
        if menu["is_active"] == 0:
            return None, 0, "'" + menu["name"] + "'은(는) 더 이상 판매하지 않는 메뉴예요.", 409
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
# cash_received, cash_change는 현금 결제일 때만 값을 넣는다 (아니면 None)
def insert_order(cur, day_id, order_no, channel, status, payment_method, payment_status, lines, total, paid_at,
                 cash_received=None, cash_change=None):
    # 결제용 임의 토큰을 만든다 (주문 id를 추측해서 남의 주문을 결제하지 못하게)
    token = uuid.uuid4().hex
    # 지금 시각을 구한다
    created = now_kst()
    # 주문 한 줄을 넣는다
    cur.execute(
        "INSERT INTO orders (truck_id, business_day_id, order_no, token, channel, status, "
        "payment_method, payment_status, total_price, created_at, paid_at, cash_received, cash_change) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
        (TRUCK_ID, day_id, order_no, token, channel, status, payment_method, payment_status, total, created, paid_at,
         cash_received, cash_change),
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


# 한 영업일의 진행 중(접수+조리중) 주문 수를 세는 함수
def count_active_orders(cur, day_id):
    # 접수·조리중 상태인 주문 수를 센다
    cur.execute(
        "SELECT COUNT(*) AS cnt FROM orders WHERE business_day_id = %s AND status IN ('RECEIVED', 'COOKING')",
        (day_id,),
    )
    # 센 결과를 돌려준다
    return cur.fetchone()["cnt"]


# 모바일 주문이 막혔는지 확인하는 함수
# 돌려주는 값: (막힌 이유, 진행 중 주문 수) / 이유는 "수동", "자동", 안 막혔으면 None
def mobile_block_reason(cur, day):
    # 진행 중 주문 수를 센다
    active = count_active_orders(cur, day["id"])
    # 운영자가 직접 일시 중지했으면 "수동"
    if day.get("mobile_paused") == 1:
        return "수동", active
    # 진행 중 주문이 최대치 이상이면 "자동"
    if active >= MAX_ACTIVE_ORDERS:
        return "자동", active
    # 막히지 않았으면 None
    return None, active


# 모바일 주문이 막혔을 때 보낼 메시지를 만드는 함수
def mobile_block_message(active):
    # 대기 건수를 넣어서 메시지를 만든다
    return "주문이 많아 잠시 모바일 주문을 받지 않아요 (대기 " + str(active) + "건)"


# 한 영업일의 평균 조리 시간(분)을 구하는 함수 (최근 완료 주문 기준, 기록이 없으면 기본값)
def average_cook_minutes(cur, day_id):
    # 조리 시작과 완료 시각이 모두 있는 주문을 최근 완료 순으로 가져온다
    cur.execute(
        "SELECT cooking_at, done_at FROM orders WHERE business_day_id = %s "
        "AND cooking_at IS NOT NULL AND done_at IS NOT NULL ORDER BY done_at DESC LIMIT %s",
        (day_id, COOK_SAMPLE_SIZE),
    )
    # 가져온 줄들
    rows = cur.fetchall()
    # 기록이 없으면 기본 조리 시간을 돌려준다
    if len(rows) == 0:
        return float(DEFAULT_COOK_MINUTES)
    # 조리 시간(초)을 모두 더할 변수
    total_seconds = 0.0
    # 주문을 하나씩 확인한다
    for row in rows:
        # 완료 시각에서 조리 시작 시각을 뺀다
        spent = row["done_at"] - row["cooking_at"]
        # 걸린 초를 더한다
        total_seconds = total_seconds + spent.total_seconds()
    # 평균 초를 구한다
    average_seconds = total_seconds / len(rows)
    # 분으로 바꾼다
    average_minutes = average_seconds / 60.0
    # 소수 첫째 자리까지 반올림해서 돌려준다
    return round(average_minutes, 1)


# 주문 하나의 예상 대기 시간(분)을 구하는 함수
def estimate_minutes(order, waiting_ahead, average_minutes):
    # 접수 상태면 (앞 대기 수 + 1) x 평균 조리 시간
    if order["status"] == "RECEIVED":
        # 기다릴 시간을 구한다
        wait = (waiting_ahead + 1) * average_minutes
        # 분 단위로 올림해서 돌려준다
        return int(math.ceil(wait))
    # 조리중이면 평균 조리 시간에서 조리 시작 후 지난 시간을 뺀다
    if order["status"] == "COOKING":
        # 조리 시작 후 지난 시간
        passed = now_kst() - order["cooking_at"]
        # 지난 시간을 분으로 바꾼다
        passed_minutes = passed.total_seconds() / 60.0
        # 남은 시간을 분 단위로 올림한다
        left = int(math.ceil(average_minutes - passed_minutes))
        # 최소 1분으로 둔다
        if left < 1:
            left = 1
        # 남은 시간을 돌려준다
        return left
    # 완료 이후(완료·수령완료·취소)면 0
    return 0


# 메뉴 이름을 검사하는 함수 (돌려주는 값: (정리된 이름, 오류 메시지))
def check_menu_name(raw_name):
    # 글자가 아니면 거부한다
    if not isinstance(raw_name, str):
        return None, "메뉴 이름을 입력해 주세요."
    # 앞뒤 빈칸을 지운다
    name = raw_name.strip()
    # 비어 있으면 거부한다
    if name == "":
        return None, "메뉴 이름을 입력해 주세요."
    # 너무 길면 거부한다 (DB 칸 크기 100자)
    if len(name) > 100:
        return None, "메뉴 이름은 100자 이하로 입력해 주세요."
    # 정리된 이름을 돌려준다
    return name, None


# 메뉴 가격을 검사하는 함수 (돌려주는 값: (가격, 오류 메시지))
def check_menu_price(raw_price):
    # true/false는 숫자로 보지 않는다
    if isinstance(raw_price, bool):
        return None, "가격은 숫자로 입력해 주세요."
    # 정수가 아니면 거부한다 (글자나 소수 포함)
    if not isinstance(raw_price, int):
        return None, "가격은 숫자로 입력해 주세요."
    # 0 이하면 거부한다
    if raw_price <= 0:
        return None, "가격은 0원보다 커야 해요."
    # 검사한 가격을 돌려준다
    return raw_price, None


# 활성 메뉴 중에 같은 이름이 있는지 확인하는 함수 (skip_id는 자기 자신을 빼고 볼 때 사용)
def menu_name_taken(cur, name, skip_id):
    # 같은 이름인 활성 메뉴 수를 센다 (자기 자신은 뺀다)
    cur.execute(
        "SELECT COUNT(*) AS cnt FROM menus WHERE truck_id = %s AND is_active = 1 AND name = %s AND id <> %s",
        (TRUCK_ID, name, skip_id),
    )
    # 1개 이상이면 이미 있는 이름이다
    return cur.fetchone()["cnt"] > 0


# DB의 메뉴 한 줄을 화면에 보낼 모양으로 바꾸는 함수 (운영자용)
def menu_to_dict(row):
    # 품절 여부를 True/False로 바꾼다
    sold_out = False
    # DB 값이 1이면 품절
    if row["sold_out"] == 1:
        sold_out = True
    # 판매 중 여부를 True/False로 바꾼다
    is_active = False
    # DB 값이 1이면 판매 중
    if row["is_active"] == 1:
        is_active = True
    # 메뉴 정보를 사전으로 돌려준다
    return {
        "id": row["id"],
        "name": row["name"],
        "price": row["price"],
        "sold_out": sold_out,
        "is_active": is_active,
        "sort_order": row["sort_order"],
    }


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
        # 모바일 주문을 받을 수 있는지 (영업 중이 아니면 False)
        mobile_open = False
        # 막힌 이유 ("수동" / "자동" / 없으면 None)
        pause_reason = None
        # 진행 중 주문 수
        active_count = 0
        # 영업 중이면 막혔는지 확인한다
        if day is not None:
            # 막힌 이유와 진행 중 주문 수를 구한다
            pause_reason, active_count = mobile_block_reason(cur, day)
            # 막힌 이유가 없으면 모바일 주문을 받을 수 있다
            if pause_reason is None:
                mobile_open = True
        # 결과를 돌려준다
        return jsonify({
            "ok": True,
            "truck_name": TRUCK_NAME,
            "is_open": is_open,
            "mobile_open": mobile_open,
            "pause_reason": pause_reason,
            "active_count": active_count,
            "server": SERVER_NAME,
        })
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
        # 이 트럭의 판매 중인(삭제되지 않은) 메뉴를 정렬 순서대로 가져온다
        cur.execute(
            "SELECT id, name, price, sold_out FROM menus WHERE truck_id = %s AND is_active = 1 ORDER BY sort_order, id",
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


# 손님 호출 화면 API (로그인 없음, 주문번호만 보낸다: 메뉴·금액·결제 정보는 넣지 않는다)
@app.route("/api/board", methods=["GET"])
def board():
    # DB에 접속한다
    conn = get_conn()
    # 커서를 만든다
    cur = conn.cursor()
    # 마지막에 연결을 꼭 닫기 위해 try를 쓴다
    try:
        # 가장 최근 영업일을 찾는다
        day = find_latest_day(cur)
        # 영업일이 없으면 빈 목록을 돌려준다
        if day is None:
            return jsonify({"ok": True, "biz_date": None, "is_open": False, "cooking": [], "ready": [],
                            "new_order_no": None, "new_onsite_nos": [], "server": SERVER_NAME})
        # 조리중인 주문번호를 번호 순서대로 가져온다
        cur.execute(
            "SELECT order_no FROM orders WHERE business_day_id = %s AND status = 'COOKING' ORDER BY order_no",
            (day["id"],),
        )
        # 가져온 줄들
        cooking_rows = cur.fetchall()
        # 조리중 번호 목록
        cooking = []
        # 번호만 꺼내서 넣는다
        for row in cooking_rows:
            cooking.append(row["order_no"])
        # 완료(수령 전)된 주문번호를 번호 순서대로 가져온다
        cur.execute(
            "SELECT order_no FROM orders WHERE business_day_id = %s AND status = 'DONE' ORDER BY order_no",
            (day["id"],),
        )
        # 가져온 줄들
        ready_rows = cur.fetchall()
        # 완료 번호 목록
        ready = []
        # 번호만 꺼내서 넣는다
        for row in ready_rows:
            ready.append(row["order_no"])
        # 60초 전 시각을 구한다
        since = now_kst() - timedelta(seconds=60)
        # 최근 60초 안에 접수된 주문 중 가장 최근 1건의 번호를 가져온다
        cur.execute(
            "SELECT order_no FROM orders WHERE business_day_id = %s AND order_no IS NOT NULL "
            "AND paid_at >= %s ORDER BY paid_at DESC, order_no DESC LIMIT 1",
            (day["id"], since),
        )
        # 찾은 줄
        newest = cur.fetchone()
        # 새 주문번호 (없으면 None)
        new_order_no = None
        # 찾았으면 번호를 넣는다
        if newest is not None:
            new_order_no = newest["order_no"]
        # 최근 60초 안에 접수된 현장 주문 번호를 오래된 순으로 가져온다 (호출 화면에서 주문별 QR을 띄우기 위해)
        cur.execute(
            "SELECT order_no FROM orders WHERE business_day_id = %s AND channel = 'ONSITE' "
            "AND order_no IS NOT NULL AND paid_at >= %s ORDER BY paid_at, order_no",
            (day["id"], since),
        )
        # 가져온 줄들
        onsite_rows = cur.fetchall()
        # 새 현장 주문 번호 목록
        new_onsite_nos = []
        # 번호만 꺼내서 넣는다
        for row in onsite_rows:
            new_onsite_nos.append(row["order_no"])
        # 결과를 돌려준다
        return jsonify({
            "ok": True,
            "biz_date": day["biz_date"].strftime("%Y-%m-%d"),
            "is_open": day["is_open"] == 1,
            "cooking": cooking,
            "ready": ready,
            "new_order_no": new_order_no,
            "new_onsite_nos": new_onsite_nos,
            "server": SERVER_NAME,
        })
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
        # 모바일 주문이 막혔는지 확인한다 (운영자 일시 중지 또는 주문 폭주)
        reason, active = mobile_block_reason(cur, day)
        # 막혔으면 거부한다
        if reason is not None:
            return error_response(mobile_block_message(active), 409)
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
        # 결제 직전에 모바일 주문이 막혔는지 다시 확인한다 (영업일 줄을 잠근 상태라 동시에 통과하지 못한다)
        reason, active = mobile_block_reason(cur, day)
        # 막혔으면 주문은 결제 대기로 그대로 두고 거부한다 (나중에 다시 결제 가능)
        if reason is not None:
            conn.rollback()
            return error_response(mobile_block_message(active), 409)
        # 결제 직전에 품절 여부를 다시 확인한다
        items = load_items(cur, order["id"])
        # 품절된 메뉴 이름을 모을 리스트
        sold_out_names = []
        # 주문한 메뉴를 하나씩 확인한다
        for item in items:
            # 메뉴의 현재 품절·판매 여부를 가져온다
            cur.execute("SELECT sold_out, is_active FROM menus WHERE id = %s", (item["menu_id"],))
            # 가져온 메뉴
            menu = cur.fetchone()
            # 메뉴가 없어졌거나 품절이면 이름을 모은다
            if menu is None or menu["sold_out"] == 1:
                sold_out_names.append(item["menu_name"])
            # 삭제된 메뉴도 이름을 모은다
            elif menu["is_active"] == 0:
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
        # 이 영업일의 평균 조리 시간(분)을 구한다
        average_minutes = average_cook_minutes(cur, day["id"])
        # 예상 대기 시간(분)을 넣는다
        result["estimated_minutes"] = estimate_minutes(order, ahead, average_minutes)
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
        # 모바일 주문이 막힌 이유와 진행 중 주문 수를 구한다
        reason, active = mobile_block_reason(cur, day)
        # 운영자가 직접 일시 중지했는지
        mobile_paused = day["mobile_paused"] == 1
        # 모바일 주문을 받을 수 있는지
        mobile_open = reason is None
        # 영업 중이면 날짜와 시작 시각, 모바일 주문 상태를 돌려준다
        return jsonify({
            "ok": True,
            "is_open": True,
            "biz_date": day["biz_date"].strftime("%Y-%m-%d"),
            "opened_at": time_text(day["opened_at"]),
            "last_order_no": day["last_order_no"],
            "mobile_paused": mobile_paused,
            "mobile_open": mobile_open,
            "pause_reason": reason,
            "active_count": active,
            "max_active_orders": MAX_ACTIVE_ORDERS,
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
        # 오늘 영업일 줄이 없으면 만들고, 있으면 다시 연다 (주문번호는 이어서 발급, 모바일 일시 중지는 풀린 상태로)
        cur.execute(
            "INSERT INTO business_days (truck_id, biz_date, is_open, opened_at, last_order_no) "
            "VALUES (%s, %s, 1, %s, 0) "
            "ON DUPLICATE KEY UPDATE is_open = 1, closed_at = NULL, mobile_paused = 0",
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


# 모바일 주문 일시 중지 값을 바꾸는 공통 함수 (paused_value: 1이면 중지, 0이면 재개)
def set_mobile_paused(paused_value, done_message):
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
        # 영업 중이 아니면 거부한다
        if day is None:
            conn.rollback()
            return error_response("영업 중이 아니에요.", 409)
        # 일시 중지 값을 저장한다
        cur.execute("UPDATE business_days SET mobile_paused = %s WHERE id = %s", (paused_value, day["id"]))
        # 저장한다
        conn.commit()
        # 바뀐 값으로 영업일을 다시 읽는다
        day = find_open_day(cur, False)
        # 막힌 이유와 진행 중 주문 수를 다시 구한다
        reason, active = mobile_block_reason(cur, day)
        # 결과를 돌려준다
        return jsonify({
            "ok": True,
            "message": done_message,
            "mobile_paused": paused_value == 1,
            "mobile_open": reason is None,
            "pause_reason": reason,
            "active_count": active,
        })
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


# 모바일 주문 일시 중지 API (현장 주문은 계속 받는다)
@app.route("/api/admin/day/pause", methods=["POST"])
def admin_pause_mobile():
    # 일시 중지(1)로 바꾼다
    return set_mobile_paused(1, "모바일 주문을 일시 중지했어요. 현장 주문은 계속 받을 수 있어요.")


# 모바일 주문 재개 API
@app.route("/api/admin/day/resume", methods=["POST"])
def admin_resume_mobile():
    # 재개(0)로 바꾼다
    return set_mobile_paused(0, "모바일 주문을 다시 받아요.")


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
        # 이 영업일의 평균 조리 시간(분)을 구한다
        average_minutes = average_cook_minutes(cur, day["id"])
        # 결과를 돌려준다
        return jsonify({
            "ok": True,
            "biz_date": day["biz_date"].strftime("%Y-%m-%d"),
            "is_open": day["is_open"] == 1,
            "orders": orders,
            "avg_cook_minutes": average_minutes,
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
    # 현장 결제 수단은 카드, 계좌이체, 현금만 허용한다
    if payment_method != "CARD" and payment_method != "TRANSFER" and payment_method != "CASH":
        return error_response("결제 수단(카드/계좌이체/현금)을 선택해 주세요.", 400)
    # 현금으로 받은 금액 (현금이 아니면 None으로 둔다)
    cash_received = None
    # 현금 결제면 받은 금액을 검사한다
    if payment_method == "CASH":
        # 받은 금액을 읽는다
        cash_received = body.get("cash_received")
        # true/false는 금액으로 보지 않는다
        if isinstance(cash_received, bool):
            return error_response("현금 결제는 받은 금액을 숫자로 입력해 주세요.", 400)
        # 정수가 아니면 거부한다 (없음, 글자, 소수 포함)
        if not isinstance(cash_received, int):
            return error_response("현금 결제는 받은 금액을 숫자로 입력해 주세요.", 400)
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
        # 거스름돈 (현금이 아니면 None)
        cash_change = None
        # 현금 결제면 받은 금액이 합계 이상인지 확인하고 거스름돈을 계산한다
        if payment_method == "CASH":
            # 받은 금액이 합계보다 적으면 거부한다
            if cash_received < total:
                conn.rollback()
                return error_response("받은 금액이 합계(" + format(total, ",") + "원)보다 적어요.", 400)
            # 거스름돈 = 받은 금액 - 합계
            cash_change = cash_received - total
        # 새 주문번호를 발급한다
        new_no = next_order_no(cur, day)
        # 접수 + 결제완료 상태로 주문을 넣는다 (현금이면 받은 금액과 거스름돈도 저장)
        order_id, token = insert_order(
            cur, day["id"], new_no, "ONSITE", "RECEIVED", payment_method, "PAID", lines, total, now_kst(),
            cash_received, cash_change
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
        # 수령완료면 수령 시각
        if new_status == "PICKED_UP":
            time_column = "picked_at"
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


# 운영자 메뉴 전체 목록 API (삭제해서 숨긴 메뉴도 포함)
@app.route("/api/admin/menus", methods=["GET"])
def admin_list_menus():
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
        # 이 트럭의 모든 메뉴를 판매 중인 것 먼저, 정렬 순서대로 가져온다
        cur.execute(
            "SELECT id, name, price, sold_out, is_active, sort_order FROM menus WHERE truck_id = %s "
            "ORDER BY is_active DESC, sort_order, id",
            (TRUCK_ID,),
        )
        # 가져온 메뉴 줄들
        rows = cur.fetchall()
        # 화면에 보낼 메뉴 목록
        menus = []
        # 메뉴를 하나씩 바꾼다
        for row in rows:
            # 목록에 넣는다
            menus.append(menu_to_dict(row))
        # 메뉴 목록을 돌려준다
        return jsonify({"ok": True, "menus": menus})
    # 성공하든 실패하든 마지막에 실행한다
    finally:
        # 커서를 닫는다
        cur.close()
        # 연결을 닫는다
        conn.close()


# 운영자가 메뉴를 추가하는 API (맨 뒤 순서로 들어간다)
@app.route("/api/admin/menus", methods=["POST"])
def admin_add_menu():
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
    # 메뉴 이름을 검사한다
    name, name_error = check_menu_name(body.get("name"))
    # 이름이 잘못되었으면 거부한다
    if name_error is not None:
        return error_response(name_error, 400)
    # 가격을 검사한다
    price, price_error = check_menu_price(body.get("price"))
    # 가격이 잘못되었으면 거부한다
    if price_error is not None:
        return error_response(price_error, 400)
    # DB에 접속한다
    conn = get_conn()
    # 커서를 만든다
    cur = conn.cursor()
    # 오류가 나면 되돌리고, 마지막에 연결을 닫기 위해 try를 쓴다
    try:
        # 트럭 줄을 잠근다 (두 요청이 동시에 같은 이름을 넣지 못하게)
        cur.execute("SELECT id FROM trucks WHERE id = %s FOR UPDATE", (TRUCK_ID,))
        # 잠금 결과를 받는다
        cur.fetchone()
        # 같은 이름의 활성 메뉴가 있으면 거부한다
        if menu_name_taken(cur, name, 0):
            conn.rollback()
            return error_response("'" + name + "' 메뉴가 이미 있어요.", 400)
        # 지금 가장 큰 정렬 순서를 구한다 (메뉴가 없으면 0)
        cur.execute("SELECT COALESCE(MAX(sort_order), 0) AS max_order FROM menus WHERE truck_id = %s", (TRUCK_ID,))
        # 맨 뒤 순서 = 가장 큰 순서 + 1
        next_order = cur.fetchone()["max_order"] + 1
        # 새 메뉴를 넣는다 (품절 아님, 판매 중)
        cur.execute(
            "INSERT INTO menus (truck_id, name, price, sold_out, sort_order, is_active) VALUES (%s, %s, %s, 0, %s, 1)",
            (TRUCK_ID, name, price, next_order),
        )
        # 새 메뉴 번호
        new_id = cur.lastrowid
        # 저장한다
        conn.commit()
        # 넣은 메뉴를 다시 읽는다
        cur.execute("SELECT id, name, price, sold_out, is_active, sort_order FROM menus WHERE id = %s", (new_id,))
        # 다시 읽은 메뉴
        row = cur.fetchone()
        # 결과를 돌려준다
        return jsonify({"ok": True, "message": "'" + name + "' 메뉴를 추가했어요.", "menu": menu_to_dict(row)}), 201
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


# 운영자가 메뉴의 품절 여부, 이름, 가격을 바꾸는 API (보낸 값만 바꾼다)
@app.route("/api/admin/menus/<int:menu_id>", methods=["PATCH"])
def admin_update_menu(menu_id):
    # 관리자 키를 검사한다
    denied = check_admin()
    # 틀리면 실패 응답을 돌려준다
    if denied is not None:
        return denied
    # 요청 본문(JSON)을 읽는다
    body = request.get_json(silent=True)
    # 본문이 사전 모양이 아니면 빈 사전으로 둔다
    if not isinstance(body, dict):
        body = {}
    # 바꿀 값이 하나도 없으면 거부한다
    if "sold_out" not in body and "name" not in body and "price" not in body:
        return error_response("바꿀 값(sold_out, name, price)을 하나 이상 보내 주세요.", 400)
    # DB에 저장할 품절 숫자 (보내지 않았으면 None)
    sold_out_value = None
    # 품절 여부를 보냈으면 검사한다
    if "sold_out" in body:
        # 품절 여부를 읽는다
        sold_out = body.get("sold_out")
        # True/False가 아니면 거부한다
        if sold_out is not True and sold_out is not False:
            return error_response("sold_out 값은 true 또는 false 여야 해요.", 400)
        # 품절이 아니면 0
        sold_out_value = 0
        # 품절이면 1로 바꾼다
        if sold_out is True:
            sold_out_value = 1
    # 새 이름 (보내지 않았으면 None)
    new_name = None
    # 이름을 보냈으면 검사한다
    if "name" in body:
        # 이름을 검사한다
        new_name, name_error = check_menu_name(body.get("name"))
        # 이름이 잘못되었으면 거부한다
        if name_error is not None:
            return error_response(name_error, 400)
    # 새 가격 (보내지 않았으면 None)
    new_price = None
    # 가격을 보냈으면 검사한다
    if "price" in body:
        # 가격을 검사한다
        new_price, price_error = check_menu_price(body.get("price"))
        # 가격이 잘못되었으면 거부한다
        if price_error is not None:
            return error_response(price_error, 400)
    # DB에 접속한다
    conn = get_conn()
    # 커서를 만든다
    cur = conn.cursor()
    # 오류가 나면 되돌리고, 마지막에 연결을 닫기 위해 try를 쓴다
    try:
        # 트럭 줄을 잠근다 (두 요청이 동시에 같은 이름으로 바꾸지 못하게)
        cur.execute("SELECT id FROM trucks WHERE id = %s FOR UPDATE", (TRUCK_ID,))
        # 잠금 결과를 받는다
        cur.fetchone()
        # 메뉴가 있는지 확인한다
        cur.execute("SELECT id, name, is_active FROM menus WHERE id = %s AND truck_id = %s", (menu_id, TRUCK_ID))
        # 찾은 메뉴
        menu = cur.fetchone()
        # 없으면 404
        if menu is None:
            conn.rollback()
            return error_response("메뉴를 찾을 수 없어요.", 404)
        # 삭제된 메뉴는 바꿀 수 없다
        if menu["is_active"] == 0:
            conn.rollback()
            return error_response("삭제된 메뉴는 바꿀 수 없어요.", 409)
        # 새 이름이 다른 활성 메뉴와 겹치면 거부한다
        if new_name is not None and menu_name_taken(cur, new_name, menu_id):
            conn.rollback()
            return error_response("'" + new_name + "' 메뉴가 이미 있어요.", 400)
        # 품절 여부를 보냈으면 저장한다
        if sold_out_value is not None:
            cur.execute("UPDATE menus SET sold_out = %s WHERE id = %s", (sold_out_value, menu_id))
        # 이름을 보냈으면 저장한다
        if new_name is not None:
            cur.execute("UPDATE menus SET name = %s WHERE id = %s", (new_name, menu_id))
        # 가격을 보냈으면 저장한다
        if new_price is not None:
            cur.execute("UPDATE menus SET price = %s WHERE id = %s", (new_price, menu_id))
        # 저장한다
        conn.commit()
        # 바뀐 메뉴를 다시 읽는다
        cur.execute("SELECT id, name, price, sold_out, is_active, sort_order FROM menus WHERE id = %s", (menu_id,))
        # 다시 읽은 메뉴를 화면용 사전으로 바꾼다
        updated = menu_to_dict(cur.fetchone())
        # 결과를 돌려준다 (기존 응답 칸 id, name, sold_out은 그대로 두고 price와 menu를 더한다)
        return jsonify({
            "ok": True,
            "id": menu_id,
            "name": updated["name"],
            "sold_out": updated["sold_out"],
            "price": updated["price"],
            "menu": updated,
        })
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


# 운영자가 메뉴를 삭제하는 API (실제로 지우지 않고 숨긴다: 지난 주문 내역을 지키기 위해)
@app.route("/api/admin/menus/<int:menu_id>", methods=["DELETE"])
def admin_delete_menu(menu_id):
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
        # 메뉴를 잠그고 찾는다
        cur.execute(
            "SELECT id, name, is_active FROM menus WHERE id = %s AND truck_id = %s FOR UPDATE",
            (menu_id, TRUCK_ID),
        )
        # 찾은 메뉴
        menu = cur.fetchone()
        # 없으면 404
        if menu is None:
            conn.rollback()
            return error_response("메뉴를 찾을 수 없어요.", 404)
        # 이미 삭제된 메뉴면 알려준다
        if menu["is_active"] == 0:
            conn.rollback()
            return error_response("이미 삭제된 메뉴예요.", 409)
        # 판매 중 표시를 끈다 (손님 화면과 주문에서 빠진다)
        cur.execute("UPDATE menus SET is_active = 0 WHERE id = %s", (menu_id,))
        # 저장한다
        conn.commit()
        # 결과를 돌려준다
        return jsonify({"ok": True, "id": menu_id, "name": menu["name"], "message": "'" + menu["name"] + "' 메뉴를 삭제했어요."})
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
        # 총 판매 수량 (취소 제외)
        total_qty = 0
        # 미수령 주문 수 (영업 종료 때까지 받아 가지 않은 완료 주문)
        unclaimed_count = 0
        # 영업이 끝났는지 (끝났을 때만 미수령을 판단한다)
        day_closed = day["is_open"] != 1
        # 주문을 하나씩 처리한다
        for row in rows:
            # 상세 메뉴를 가져온다
            items = load_items(cur, row["id"])
            # 주문을 화면용 사전으로 바꾼다
            order_dict = order_to_dict(row, items)
            # 상태 한글 이름
            label = STATUS_LABELS.get(row["status"], row["status"])
            # 미수령 여부 (기본은 아님)
            unclaimed = False
            # 영업이 끝났는데 아직 '완료'에 머문 주문은 미수령이다
            if day_closed and row["status"] == "DONE":
                # 미수령으로 표시한다
                unclaimed = True
                # 최종 상태 이름을 미수령으로 바꾼다
                label = "미수령"
                # 미수령 수를 1 늘린다
                unclaimed_count = unclaimed_count + 1
            # 최종 상태 이름을 넣는다 (status_label은 원래 값 그대로 둔다)
            order_dict["final_status_label"] = label
            # 미수령 여부를 넣는다
            order_dict["unclaimed"] = unclaimed
            # 주문 목록에 넣는다
            result["orders"].append(order_dict)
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
                # 총 판매 수량에 더한다
                total_qty = total_qty + item["qty"]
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
            "total_qty": total_qty,
            "unclaimed_count": unclaimed_count,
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
