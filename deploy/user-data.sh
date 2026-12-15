#!/bin/bash
# ------------------------------------------------------------
# Launch Template의 "사용자 데이터"에 붙여 넣는 스크립트
# Auto Scaling이 새 EC2를 띄우면 처음 부팅할 때 이 스크립트가 자동으로 실행된다
# 아래 "직접 채울 값" 4줄만 바꿔서 붙여 넣는다
# ------------------------------------------------------------

# ===== 직접 채울 값 =====
# GitHub 저장소 주소 (Public 저장소)
REPO_URL="https://github.com/sua050806/foodtruck-order.git"
# RDS 엔드포인트
DB_HOST="foodtruck-db.xxxxxxxx.ap-northeast-2.rds.amazonaws.com"
# RDS 마스터 비밀번호
DB_PASSWORD="RDS비밀번호"
# 운영자 화면 관리자 키
ADMIN_KEY="관리자키"
# ========================

# 실행 기록을 /var/log/user-data.log 에 남긴다 (문제가 생기면 이 파일을 확인)
exec > /var/log/user-data.log 2>&1

# 패키지 목록을 새로 받는다
apt-get update -y
# Docker, Docker Compose, Git, MySQL 접속 도구를 설치한다
apt-get install -y docker.io docker-compose-v2 git mysql-client
# Docker를 켜고, 재부팅해도 자동으로 켜지게 한다
systemctl enable --now docker
# ubuntu 사용자도 sudo 없이 docker를 쓸 수 있게 한다
usermod -aG docker ubuntu

# RDS에 foodtruck 데이터베이스가 없으면 만든다 (한글이 깨지지 않게 utf8mb4로)
mysql -h "$DB_HOST" -u admin -p"$DB_PASSWORD" -e "CREATE DATABASE IF NOT EXISTS foodtruck CHARACTER SET utf8mb4"

# 코드를 받을 폴더로 이동한다
cd /home/ubuntu
# 저장소를 내려받는다
git clone "$REPO_URL" app
# 내려받은 폴더로 이동한다
cd app

# 환경변수 파일(.env)을 만든다
cat > .env <<EOF
DB_HOST=$DB_HOST
DB_PORT=3306
DB_USER=admin
DB_PASSWORD=$DB_PASSWORD
DB_NAME=foodtruck
ADMIN_KEY=$ADMIN_KEY
TRUCK_NAME=달려라 푸드트럭
MAX_ACTIVE_ORDERS=15
EOF

# 폴더 주인을 ubuntu 사용자로 바꾼다
chown -R ubuntu:ubuntu /home/ubuntu/app
# nginx + api 컨테이너를 만들고 실행한다
docker compose up -d --build
