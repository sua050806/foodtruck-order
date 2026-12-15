# 가벼운 nginx 공식 이미지를 기반으로 한다
FROM nginx:1.27-alpine
# 기본 설정 파일을 우리 설정으로 바꾼다
COPY nginx.conf /etc/nginx/conf.d/default.conf
# 화면 파일을 nginx 폴더로 복사한다
COPY html/ /usr/share/nginx/html/
