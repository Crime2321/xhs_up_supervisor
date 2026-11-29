#!/usr/bin/env bash
# 把构建产物同步到 nginx 站点目录
set -e
cd "$(dirname "$0")"
sudo install -d -o www-data -g www-data /var/www/xhs
sudo install -m 644 -o www-data -g www-data site/index.html /var/www/xhs/index.html
[ -f site/avatar.png ] && sudo install -m 644 -o www-data -g www-data site/avatar.png /var/www/xhs/avatar.png
echo "published $(date '+%H:%M:%S') -> http://127.0.0.1/"