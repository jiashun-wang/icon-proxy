#!/usr/bin/env python3
"""在完整转换完后，构建新的 dist；不原地改写已有 dist，失败保持旧版。"""
from argparse import ArgumentParser
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from urllib.parse import quote

ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT/'lib'))
from conversion_session import checksum,work_arguments,source_digest,valid_image


def manifest_for(group, cfg):
    # 交付名 = 来源原名仅改扩展名；碰撞用 variant 目标文件名，避免文件相互覆盖。
    # 原图同一路径的原生 WebP 仍逐字节保留；.variant-2 在实际 name 和 URL 中都可见。
    prefix=cfg['prefix']
    folder=group[0]['manifest_root']
    leaf=folder.rsplit('/',1)[-1]
    title=prefix+leaf
    base=cfg['base'].rstrip('/')+'/'+( '' if cfg['set_dir']=='.' else cfg['set_dir'].rstrip('/')+'/' )
    safe="._+-!~()*,:@;$&"
    icons=[]
    for r in sorted(group,key=lambda r:r['target']):
        # URL 名称与交付的实际文件一致，第二份冲突图使用 .variant-2 后缀，两项均保留。
        output_name=r['target'].rsplit('/',1)[-1]
        path=r['target']
        if r['parents']=='.':path=output_name
        url=base+'/'.join(quote(segment,safe=safe) for segment in path.split('/'))
        icons.append({'name':output_name,'url':url})
    title_key=''.join(c if c in 'abcdefghijklmnopqrstuvwxyz0123456789-_' else '_'+c.encode('utf-8').hex().upper() for c in title)+'.json'
    return title_key,{'name':title,'icons':icons}


def main():
    p=ArgumentParser();p.add_argument('source',type=Path);p.add_argument('work',type=Path);p.add_argument('target',type=Path);p.add_argument('--config',type=Path,required=True);args=p.parse_args()
    source,work,target=args.source.resolve(strict=True),args.work.resolve(strict=True),args.target.resolve()
    rows=json.loads((work/'images.json').read_text(encoding='utf-8'))
    if (work/'source.sha256').read_text().strip()!=source_digest(source):raise ValueError('源目录与转换校验时不同；不发布')
    for r in rows:
        out=work/'stage'/r['target'];fp=work/'checks'/f'{r["index"]}.sha256'
        if r.get('state')!='complete' or not out.is_file() or out.is_symlink() or not valid_image(out) or not fp.is_file() or checksum(out)!=fp.read_text().strip():raise ValueError(f'未完成或输出与校验记录不同：{r["target"]}')
    release=work/'release'
    if release.exists():
        if not release.is_dir() or release.is_symlink():raise ValueError('待发布目录不安全')
        shutil.rmtree(release)
    release.mkdir()
    groups={}
    for r in rows:
        parent=r['parents']; groups.setdefault(parent,[]).append(r)
        # 嵌套子目录仍属于其顶层图标集，不能为最后一个子目录单独生成挂不上清单的集合。
        folder=parent.split('/',1)[0] if parent!='.' else '.'
        r['manifest_root']=folder
        out=release/r['target'];out.parent.mkdir(parents=True,exist_ok=True);os.link(work/'stage'/r['target'],out)
    grouping={}
    for r in rows:grouping.setdefault(r['manifest_root'],[]).append(r)
    cfg=work_arguments(args.config)
    for folder,group in grouping.items():
        if folder=='.':continue
        name,manifest=manifest_for(group,cfg)
        if (release/name).exists():raise ValueError(f'重复 JSON 文件名：{name}')
        (release/name).write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    env=os.environ.copy();env.update(ICON_PROXY_TARGET=str(release),ICON_PROXY_VERIFIED_SOURCE=str(source),ICONSET_DIR=cfg['set_dir'],ICON_BASE_URL=cfg['base'],PATH_SEGMENT_PREFIX=cfg['prefix'],WEBP_MAX_SIDE=cfg['max_side'],ICON_PROXY_VERIFY_PIXELS='0')
    env.pop('VERIFY_PIXELS',None)
    checked=subprocess.run([sys.executable,str(ROOT/'lib'/'verify.py')],env=env,stdin=subprocess.DEVNULL)
    if checked.returncode:raise ValueError('发布预检未通过；旧 dist 未改动')
    backup=target.parent/(target.name+'.icon-proxy-old-'+work.name)
    if backup.exists():raise ValueError(f'旧版目录已经存在：{backup}')
    if target.exists():
        if target.is_symlink() or not target.is_dir():raise ValueError('dist 必须是独立目录')
        os.rename(target,backup)
    try:os.rename(release,target)
    except BaseException:
        if not target.exists() and backup.exists():os.rename(backup,target)
        raise
    if backup.exists():shutil.rmtree(backup)
    print(f'完成：{len(rows)} 个图标，{len(grouping)} 个 JSON，目标 {target}。')
    print(f'图片格式：WebP；URL 前缀：{cfg["base"]}')
    if cfg['base'].startswith('https://raw.githubusercontent.com/Koolson/Qure/master'):
        if (ROOT.parent/'scripts'/'config.sh').read_text()==(args.config.read_text()):
            print('注意：默认 ICON_BASE_URL 仍指向 Qure 上游；正式托管前请在 config 中改为你的实际 baseURL。')


if __name__=='__main__':
    try: main()
    except (OSError,ValueError,KeyError,json.JSONDecodeError) as e:print(f'发布失败：{e}',file=sys.stderr);raise SystemExit(1)
