// ------------------------------------------------------------
// 여러 화면에서 같이 쓰는 함수 모음
// ------------------------------------------------------------

// 서버 API를 부르는 함수 (결과: { ok, status, data })
async function callApi(path, method, body, adminKey) {
  // 요청 설정을 담을 객체를 만든다
  const options = { method: method, headers: {} };
  // 보낼 내용이 있으면
  if (body !== null && body !== undefined) {
    // JSON으로 보낸다고 알려준다
    options.headers["Content-Type"] = "application/json";
    // 내용을 JSON 글자로 바꿔 넣는다
    options.body = JSON.stringify(body);
  }
  // 관리자 키가 있으면
  if (adminKey) {
    // 헤더에 관리자 키를 넣는다
    options.headers["X-Admin-Key"] = adminKey;
  }
  // 응답을 담을 변수
  let response;
  // 네트워크 오류를 잡기 위해 try를 쓴다
  try {
    // 서버에 요청을 보낸다
    response = await fetch(path, options);
  } catch (err) {
    // 서버에 닿지 못하면 실패로 돌려준다
    return { ok: false, status: 0, data: { message: "서버에 연결할 수 없어요. 잠시 후 다시 시도해 주세요." } };
  }
  // 응답 내용을 담을 변수
  let data = {};
  // JSON이 아닐 수도 있으니 try를 쓴다
  try {
    // 응답을 JSON으로 읽는다
    data = await response.json();
  } catch (err) {
    // 읽지 못하면 기본 메시지를 넣는다
    data = { message: "서버 응답을 읽을 수 없어요." };
  }
  // 결과를 돌려준다
  return { ok: response.ok, status: response.status, data: data };
}

// 숫자를 "4,000원" 모양으로 바꾸는 함수
function won(value) {
  // 천 단위 쉼표를 붙이고 '원'을 붙인다
  return Number(value).toLocaleString("ko-KR") + "원";
}

// 태그를 만들고 클래스와 글자를 넣는 함수 (글자는 textContent로 넣어서 안전하다)
function makeEl(tag, className, text) {
  // 태그를 만든다
  const node = document.createElement(tag);
  // 클래스가 있으면 넣는다
  if (className) {
    node.className = className;
  }
  // 글자가 있으면 넣는다
  if (text !== undefined && text !== null) {
    node.textContent = text;
  }
  // 만든 태그를 돌려준다
  return node;
}

// 주문 메뉴 목록을 "닭꼬치 x2, 어묵탕 x1" 글자로 바꾸는 함수
function itemsText(items) {
  // 조각들을 모을 배열
  const parts = [];
  // 메뉴를 하나씩 확인한다
  for (let i = 0; i < items.length; i++) {
    // "이름 x수량" 조각을 넣는다
    parts.push(items[i].menu_name + " x" + items[i].qty);
  }
  // 쉼표로 이어서 돌려준다
  return parts.join(", ");
}

// "2026-12-15 10:30:00"에서 "10:30"만 꺼내는 함수
function shortTime(text) {
  // 값이 없으면 빈 글자
  if (!text) {
    return "";
  }
  // 시:분 부분만 잘라 돌려준다
  return text.substring(11, 16);
}

// 알림 상자에 메시지를 보여주는 함수 (kind: error / info / warn)
function showNotice(boxId, kind, message) {
  // 알림 상자를 찾는다
  const box = document.getElementById(boxId);
  // 메시지가 없으면 상자를 숨긴다
  if (!message) {
    box.style.display = "none";
    return;
  }
  // 종류에 맞는 클래스를 넣는다
  box.className = "notice " + kind;
  // 메시지를 넣는다
  box.textContent = message;
  // 상자를 보여준다
  box.style.display = "block";
}

// 저장된 관리자 키를 꺼내는 함수 (브라우저 탭을 닫으면 지워진다)
function getAdminKey() {
  // 세션 저장소에서 꺼낸다
  return sessionStorage.getItem("adminKey") || "";
}

// 관리자 키를 저장하는 함수
function setAdminKey(key) {
  // 세션 저장소에 저장한다
  sessionStorage.setItem("adminKey", key);
}

// 관리자 로그인을 확인하고, 안 되어 있으면 키를 묻는 함수
async function ensureAdmin() {
  // 저장된 키를 꺼낸다
  let key = getAdminKey();
  // 키가 맞을 때까지 반복한다
  while (true) {
    // 키가 없으면 물어본다
    if (!key) {
      key = window.prompt("관리자 키를 입력하세요");
    }
    // 취소를 누르면 멈춘다
    if (key === null) {
      return false;
    }
    // 서버에 키가 맞는지 물어본다
    const result = await callApi("/api/admin/check", "GET", null, key);
    // 맞으면 저장하고 끝낸다
    if (result.ok) {
      setAdminKey(key);
      return true;
    }
    // 틀리면 알리고 다시 묻는다
    window.alert("관리자 키가 올바르지 않아요.");
    // 다시 묻도록 비운다
    key = "";
  }
}

// 화면 맨 아래에 처리한 서버 이름을 보여주는 함수 (ALB 분산 확인용)
function showServer(name) {
  // 서버 이름을 넣을 칸을 찾는다
  const tag = document.getElementById("server-tag");
  // 칸이 있고 이름이 있으면 넣는다
  if (tag && name) {
    tag.textContent = "처리 서버: " + name;
  }
}
