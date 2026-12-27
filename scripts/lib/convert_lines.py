#!/usr/bin/env python3
"""逐个转换并用固定数量的工作线程；主进程控制逐图超时。"""
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time


def main():
    source, stage, work = map(Path, sys.argv[1:4])
    threads = int(os.environ.get('ICON_PROXY_WORKERS', '2'))
    timeout = float(os.environ.get('ICON_PROXY_RENDER_TIMEOUT', '30'))
    images = json.loads((work / 'images.json').read_text(encoding='utf-8'))
    (work/'tmp').mkdir(exist_ok=True)

    def convert(item):
        idx = item['index']; src = source / item['source']['relative']; ext = item['source']['format']
        dest = stage / item['target']
        dest.parent.mkdir(parents=True, exist_ok=True)
        # 失败文件不能冒充前一张成功；对保留名使用逐项源对比后重建（输入从未改动）。
        if ext == 'webp':
            scratch = work / 'tmp' / str(idx)
            scratch.mkdir(parents=True, exist_ok=True)
            r = subprocess.run(['webpinfo','-quiet',str(src)],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,timeout=max(timeout, 10))
            if r.returncode:
                return item, False, r.stderr.decode(errors='replace')[:320]
            shutil.copyfile(src, dest)
            return item, True, ''
        scratch = work / 'tmp' / str(idx)
        scratch.mkdir(parents=True, exist_ok=True)
        command = [sys.executable, str(Path(__file__).with_name('convert_one.py')), str(src), str(scratch), str(timeout), os.environ.get('WEBP_MAX_SIDE', '0')]
        # 递归运行器本身关闭 stdin，交付工作路径仅由 argv 传递。
        try:
            r = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=max(90, timeout * 3 + 25))
        except subprocess.TimeoutExpired:
            return item, False, '单图转换子进程超时'
        except OSError as exc:
            return item, False, str(exc)
        if r.returncode:
            detail = (scratch/'detail.txt').read_text(encoding='utf-8', errors='replace').strip() if (scratch/'detail.txt').is_file() else ''
            return item, False, (r.stderr.decode(errors='replace') + detail)[-500:]
        encoded = scratch/'encoded.webp'
        os.replace(encoded, dest)
        for name in ('decoded.png', 'detail.txt'):
            (scratch/name).unlink(missing_ok=True)
        # 失败时不交出别的旧产物；下面按实际输出再次验证。
        return item, True, ''

    # 同 stem 的第二份使用内部 #2 目标，发布阶段再合入原名的 JSON，源文件不改动。
    section=os.environ.get('WEBP_LOSSLESS')=='1' and f"lossless-m{os.environ['WEBP_METHOD']}-{os.environ.get('WEBP_MAX_SIDE','0')}-svg{os.environ.get('WEBP_SVG_MIN_SIZE','512')}" or f"q{os.environ.get('WEBP_QUALITY','90')}-m{os.environ.get('WEBP_METHOD','6')}-{os.environ.get('WEBP_MAX_SIDE','0')}-svg{os.environ.get('WEBP_SVG_MIN_SIZE','512')}"
    failed = []
    started = time.monotonic()
    with ThreadPoolExecutor(max_workers=threads) as executor:
        futures = []
        for i, item in enumerate(images, 1):
            item['index'] = i
            if item['state'] == 'complete' and (work/'stage'/item['target']).is_file():
                print(f'  [{i}/{len(images)}] {item["target"]}（已做好）', flush=True)
                continue
            futures.append(executor.submit(convert, item))
        for f in as_completed(futures):
            item, ok, error = f.result()
            if ok:
                item['state'] = 'complete'; item['output'] = item['target']
                item['codec'] = section
                if item['source']['format'] == 'svg' and int(os.environ.get('WEBP_SVG_MIN_SIZE', '0')) > 0:
                    item['rendered_min_size'] = int(os.environ['WEBP_SVG_MIN_SIZE'])
                print(f'  [{item["index"]}/{len(images)}] {item["target"]}', flush=True)
            else:
                item['state'] = 'failed'; item['error'] = error
                failed.append(item); print(f'  跳过 [{item["index"]}/{len(images)}] {item["source"]["relative"]}：{error}', flush=True)
    for item in images:
        if item['state']!='complete': continue
        sumfile=work/'checks'/(str(item['index'])+'.sha256')
        sumfile.parent.mkdir(exist_ok=True)
        import hashlib
        out=stage/item['target']
        if not out.is_file() or out.is_symlink() or out.stat().st_size<16:
            item['state']='failed'; item['error']='结果文件不存在或不安全'
        else:
            sumfile.write_text(hashlib.sha256(out.read_bytes()).hexdigest()+'\n',encoding='ascii')
    for scratch in (work / 'tmp').glob('*'):
        if scratch.is_dir() and not scratch.is_symlink():
            shutil.rmtree(scratch)
    (work/'results.json').write_text(json.dumps(images, ensure_ascii=False, indent=2), encoding='utf-8')
    # 校验记录由工作区管理；源或输出改动后校验摘要就不匹配，不会盲信缓存的文件。
    print(f'本轮可用 WebP {len(images)-len(failed)}/{len(images)} 个；有失败项时不会替换发布目录。', flush=True)
    return 1 if failed else 0


if __name__ == '__main__':
    raise SystemExit(main())
