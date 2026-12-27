#!/usr/bin/env python3
"""可续跑的整批转换。每次成功产物固定在工作区，校验确为 WebP；不修改上游。"""
from argparse import ArgumentParser
from collections import defaultdict
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import fcntl

from prepare_images import inventory


def checksum(p):
    h = hashlib.sha256()
    with p.open('rb') as f:
        for block in iter(lambda: f.read(1024*1024), b''):
            h.update(block)
    return h.hexdigest()


def source_digest(source):
    h = hashlib.sha256()
    for p in sorted(source.rglob('*')):
        if p.is_symlink():
            raise ValueError(f'源目录包含符号链接：{p.relative_to(source)}')
        if not p.is_file() or p.name.startswith('.'):
            continue
        h.update(p.relative_to(source).as_posix().encode() + b'\0')
        h.update(bytes.fromhex(checksum(p)))
    return h.hexdigest()


def work_arguments(config):
    # 配置由可信的项目维护者编写；只输出已定义的布局值，不直接 eval Make 传入的任意文本。
    script = '''import json, os, subprocess
loader = r\'\'\'
set -eu
unset ICON_BASE_URL ICONSET_DIR PATH_SEGMENT_PREFIX WEBP_MAX_SIDE WEBP_QUALITY WEBP_METHOD WEBP_LOSSLESS WEBP_SVG_MIN_SIZE ALLOW_ICO JSON_DIR
unset ICON_CHANNEL_BASE_URLS
for old in ${!ICON_CHANNEL_@}; do unset "$old"; done
source "$1"
printf '%s\\0%s\\0%s\\0%s\\0%s\\0%s\\0%s\\0%s\\0%s\\0%s\\0' "${ICON_BASE_URL-}" "${ICONSET_DIR-.}" "${PATH_SEGMENT_PREFIX-}" "${WEBP_MAX_SIDE-0}" "${WEBP_QUALITY-90}" "${WEBP_METHOD-6}" "${WEBP_LOSSLESS-0}" "${ALLOW_ICO-0}" "${JSON_DIR-.}" "${WEBP_SVG_MIN_SIZE-512}"
for variable in ${!ICON_CHANNEL_@}; do
    case "$variable" in ICON_CHANNEL_*_BASE_URL)
        channel=${variable#ICON_CHANNEL_}
        channel=${channel%_BASE_URL}
        printf '%s\\0%s\\0' "$channel" "${!variable}"
        ;;
    esac
done
\'\'\'
p=subprocess.run(["bash","-c",loader,"self",os.environ["SESSION_CONFIG"]],capture_output=True,check=True)
fields=p.stdout.split(b"\\0")
keys=("base","set_dir","prefix","max_side","quality","method","lossless","allow_ico","manifest_dir","svg_min_size")
heads=dict(zip(keys,(v.decode() for v in fields[:len(keys)])))
rem=fields[len(keys):]
if rem and rem[-1] == b"": rem.pop()
if len(rem)%2: raise ValueError("invalid ICON_CHANNEL_<channel>_BASE_URL entry")
heads["channel_bases"]=dict(zip((rem[i].decode() for i in range(0,len(rem),2)),(rem[i+1].decode() for i in range(0,len(rem),2))))
heads["channel_names"]=list(dict.fromkeys(os.environ.get("ICON_SESSION_CHANNELS", "").splitlines())) if os.environ.get("ICON_PROXY_CHANNEL_SELECTOR") == "1" else None
print(json.dumps(heads))'''
    process = subprocess.run([sys.executable,'-c',script],env={**os.environ,'SESSION_CONFIG':str(config),'ICON_SESSION_CHANNELS':os.environ.get('ICON_PROXY_CHANNEL_NAMES','')},capture_output=True,text=True)
    if process.returncode:
        raise RuntimeError(process.stderr.strip() or '无法读取渠道配置')
    return json.loads(process.stdout)


def valid_image(p):
    try:
        with p.open('rb') as f:
            h=f.read(12)
        return h[:4]==b'RIFF' and h[8:12]==b'WEBP' and int.from_bytes(h[4:8],'little')+8==p.stat().st_size
    except OSError:
        return False


def completed(work, rows):
    accepted=[]
    for r in rows:
        out=work/'stage'/r['target']
        # 未经本次成功校验的残留不能复用；只接受校验码一致且状态完整的输出。
        fp=work/'checks'/(str(r['index'])+'.sha256')
        ok=(r.get('state')=='complete' and fp.is_file() and out.is_file() and not out.is_symlink() and fp.read_text().strip()==checksum(out))
        accepted.append(ok)
    return accepted


def main():
    parser=ArgumentParser()
    parser.add_argument('source',type=Path);parser.add_argument('work',type=Path);parser.add_argument('target',type=Path);parser.add_argument('--config',type=Path,required=True);parser.add_argument('--allow-static-ico',action='store_true')
    a=parser.parse_args()
    work=a.work.resolve()
    if not work.is_absolute(): raise ValueError('工作区必须是绝对路径')
    source=a.source.resolve(strict=True)
    target=a.target.resolve()
    cfg=work_arguments(a.config)
    # ICO 需配置显式允许，或由命令行 --allow-static-ico 逐个记录为有损转换。
    work.mkdir(parents=True, exist_ok=True)
    # 同一项目只能有一个进程管理工作区，避免两轮启动相互覆盖状态或抢占缓存。
    lock = open(work/'session.lock','a+')
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        raise ValueError(f'此工作区正被另一构建占用：{work}')
    digest=source_digest(source)
    fp_file=work/'source.sha256'
    fp_file.parent.mkdir(parents=True, exist_ok=True)
    if int(cfg['lossless']):
        style = f"lossless-m{cfg['method']}-{cfg['max_side']}-svg{cfg['svg_min_size']}"
    else:
        style = f"q{cfg['quality']}-m{cfg['method']}-{cfg['max_side']}-svg{cfg['svg_min_size']}"
    # 旧版指纹与固定默认策略对应；新的文件按各自实际编解码设置记录。
    source_key=re.fullmatch(r'([0-9a-f]{64})(?:-(q[0-9]+-m[0-9]+-[0-9]+-svg[0-9]+))?', fp_file.read_text().strip()) if fp_file.exists() else None
    if fp_file.exists() and not source_key: raise ValueError('工作区源指纹格式无效；请换用独立构建目录')
    if source_key and source_key.group(1) != digest: raise ValueError('源目录与工作区记录不一致，不能混用旧产物')
    old_style=source_key.group(2) if source_key else None
    svg_quality=style == 'q90-m6-0-svg512'
    legacy_default=old_style is None
    if old_style is not None and old_style != style:
        if old_style=='q90-m6-0-svg0' and svg_quality: pass
        else: raise ValueError('无法读取该旧策略的独立缓存，请换用单独的输出配置与工作区')
    plan=work/'images.json'; rows=json.loads(plan.read_text(encoding='utf-8')) if plan.is_file() else None
    if rows is None:
        rows=inventory(source,work)
    for index,row in enumerate(rows,1):
        row.setdefault('index',index)
    # 精确复用同一编码设置且已验证完成的输出；旧策略只能迁移同次的 SVG 分辨率升级。
    a_int_svg_min_size = int(cfg['svg_min_size'])
    custom=cfg['lossless']=='1' or cfg['max_side']!='0' or cfg['quality']!='90' or cfg['method']!='6'
    for row in rows:
        old_owner=row.get('codec') or old_style
        if old_owner==style and row.get('state')=='complete':
            if row['source']['format']=='svg' and row.get('rendered_min_size') is None and svg_quality:
                row['rendered_min_size']=a_int_svg_min_size
            continue
        if svg_quality and row.get('state')=='complete' and row['source']['format']!='svg' and (old_owner in {'q90-m6-0-svg0'} or old_style is None):
            row['codec']=style
            continue
        row['state']='pending';row.pop('output',None)
        if row['source']['format']=='svg': row.pop('rendered_min_size',None)
    fp_file.write_text(digest + (f'-{style}' if svg_quality else '') + '\n', encoding='ascii')
    good=completed(work,rows)
    for r,ok in zip(rows,good):
        if not ok and (work/'stage'/r['target']).is_file(): (work/'stage'/r['target']).unlink()
    blocked=[]
    for row, ok in zip(rows, good):
        if ok:
            row['state']='complete'
        elif row['source']['format']=='ico' and int(cfg['allow_ico'])!=1 and not a.allow_static_ico:
            row['state']='failed'; row['error']='ICO 需明确 ALLOW_ICO=1 仅导出静态最大层'
            blocked.append(row)
        else:
            row['state']='pending'; row.pop('error',None)
    print(f'本次计划 {len(rows)} 个 WebP；已校验、可原样复用 {sum(good)} 个。',flush=True)
    if blocked:
        plan.write_text(json.dumps(rows,ensure_ascii=False,indent=2),encoding='utf-8')
        (work/'failed.tsv').write_text('源图片\t原因\n'+''.join(f'{r["source"]["relative"]}\t{r["error"]}\n' for r in blocked),encoding='utf-8')
        print(f'ICO 未启用：请设置 ALLOW_ICO=1 或 make BUILD_ARGS=--allow-static-ico；报告：{work / "failed.tsv"}',file=sys.stderr)
        return 1
    if not all(good):
        stage=work/'stage';stage.mkdir(exist_ok=True);(work/'tmp').mkdir(exist_ok=True)
        # 只调用独立 worker；每张按其索引的临时文件转换，结果不与旧缓存混写。
        env=os.environ.copy();env.update(WEBP_QUALITY=cfg['quality'],WEBP_METHOD=cfg['method'],WEBP_LOSSLESS=cfg['lossless'],WEBP_MAX_SIDE=cfg['max_side'],WEBP_SVG_MIN_SIZE=cfg['svg_min_size'],ALLOW_ICO='1' if a.allow_static_ico else cfg['allow_ico'],ICON_PROXY_RENDER_TIMEOUT=os.environ.get('RENDER_TIMEOUT','30'))
        env['ICON_PROXY_WORKERS']=os.environ.get('ICON_PROXY_WORKERS','2')
        previous_results=work/'results.json'
        if previous_results.exists(): previous_results.unlink()
        if not (work/'tmp').is_dir() or any((work/'tmp').iterdir()):
            raise ValueError('临时转换目录残留，请在确认没有其他构建运行后清空')
        run=subprocess.run([sys.executable,str(Path(__file__).with_name('convert_lines.py')),str(source),str(stage),str(work)],env=env,stdin=subprocess.DEVNULL)
        if not previous_results.is_file():
            raise ValueError(f'转换子进程未完成（{run.returncode}），请移除遗留临时文件后重试')
        rows=json.loads(previous_results.read_text(encoding='utf-8'))
        plan.write_text(json.dumps(rows,ensure_ascii=False,indent=2),encoding='utf-8')
        good=completed(work,rows)
        if run.returncode or not all(good):
            bad=[r for r,ok in zip(rows,good) if not ok]
            report=work/'failed.tsv'
            report_text='源图片\t原因\n'+''.join(f'{r.get("source",{}).get("relative",r.get("target","?"))}\t{r.get("error","") or "校验未通过"}\n' for r in bad)
            report.write_text(report_text,encoding='utf-8')
            print(f'有 {len(bad)} 个转换失败，详见 {report}；完整成功的结果保存在工作区，未发布。',file=sys.stderr)
            raise SystemExit(2)
    if not all(good):
        raise ValueError('存在未转换且无失败信息的图片，请重新运行')
    if source_digest(source)!=digest:
        raise ValueError('源目录在转换过程中发生变化，拒绝发布')
    (work/'failed.tsv').unlink(missing_ok=True)
    print(f'全部 {len(rows)} 项转换已完成，可运行单独验收发布步骤。',flush=True)


if __name__=='__main__':
    try: main()
    except (OSError,ValueError) as exc:
        print(f'错误：{exc}',file=sys.stderr);raise SystemExit(1)
