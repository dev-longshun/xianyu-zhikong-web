# 官网镜像：nginx 托管生成好的静态页面。push main 后由 GitHub Actions 构建推送 GHCR，
# 服务器上的全局 Watchtower 60 秒内拉取上线（见 README「发布」）。
FROM nginx:1.28-alpine
COPY docker/nginx.conf /etc/nginx/conf.d/default.conf
WORKDIR /usr/share/nginx/html
RUN rm -f index.html 50x.html
# 只放页面要用的文件；content/、tools/、deploy/ 等原稿和工具不进镜像
COPY index.html index.md llms.txt style.css main.js site.css site.js buy.js robots.txt sitemap.xml ./
# IndexNow 密钥文件（文件名=内容=密钥，按协议公开放在根目录；tools/indexnow.py 用）
COPY 6ac733c132fb40d98302f7ae90ecf994.txt ./
COPY tutorials ./tutorials
COPY changelog ./changelog
COPY download ./download
COPY pricing ./pricing
# 在线购买页（2026-12-08）与它用的二维码库（qrcode-generator 1.4.4，MIT，原样拷自 npm 包）
COPY buy ./buy
COPY vendor ./vendor
# 桌面客户端「教程」页和「联系作者」取的数据（tools/build_pages.py 的 app_guide 生成）
COPY app ./app
COPY img ./img
COPY fonts ./fonts
ARG REVISION=dev
# 联系方式开关关着时（tools/contact.sh off）不带二维码图片；version.txt 供发布脚本确认新版本已上线
RUN if ! grep -q 'qq-group-qr.webp' index.html; then rm -f img/qq-group-qr.webp; fi; rm -f img/wechat-qr.webp \
 && echo "${REVISION}" > version.txt
