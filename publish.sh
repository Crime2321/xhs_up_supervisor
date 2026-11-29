#!/usr/bin/env bash
# 把构建产物同步到 nginx 站点目录
set -e
cd "$(dirname "$0")"

sudo install -d -o www-data -g www-data /var/www/xhs

if command -v rsync >/dev/null 2>&1; then
  sudo rsync -a --delete --chown=www-data:www-data site/ /var/www/xhs/
else
  sudo rm -rf /var/www/xhs/images
  sudo cp -r site/. /var/www/xhs/
  sudo chown -R www-data:www-data /var/www/xhs
fi

echo "published $(date '+%H:%M:%S') -> $(du -sh /var/www/xhs | cut -f1)"
