# ① 试运行：只看计划（会分别列出 upload / delete）
aws s3 sync ./dist s3://icon --profile cloudflare --delete

aws s3 sync ./web s3://iconsets --profile cloudflare --delete

