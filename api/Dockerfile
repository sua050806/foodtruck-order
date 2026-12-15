# 파이썬 3.12 가벼운 이미지를 기반으로 한다
FROM python:3.12-slim
# 로그가 바로바로 출력되게 한다
ENV PYTHONUNBUFFERED=1
# 컨테이너 시간대를 한국으로 맞춘다 (로그 시각용)
ENV TZ=Asia/Seoul
# 작업 폴더를 /app 으로 정한다
WORKDIR /app
# 필요한 라이브러리 목록을 복사한다
COPY requirements.txt .
# 라이브러리를 설치한다
RUN pip install --no-cache-dir -r requirements.txt
# 서버 코드를 복사한다
COPY app.py .
# 5000번 포트를 쓴다고 알려준다
EXPOSE 5000
# gunicorn으로 워커 2개를 띄워 실행한다
CMD ["gunicorn", "-w", "2", "-b", "0.0.0.0:5000", "--timeout", "30", "app:app"]
