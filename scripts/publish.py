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

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / 'lib'))
from conversion_session import checksum, source_digest, valid_image, work_arguments

ROOT_MANIFEST = 'dist.json'


def manifest_name(folder):
    # 产物磁盘按来源目录原名；仅根目录图片的清单用约定名 dist.json，避免与名为 dist 的文件夹冲突。
    return ROOT_MANIFEST if folder == '.' else folder + '.json'


def manifest_for(group, root_name, cfg):
    # 交付名 = 来源名仅替换扩展名；冲突使用显式后缀，不依靠大小写区分。
    prefix = cfg['prefix']
    folder = root_name
    title = prefix + ('' if folder == '.' else folder)
    base = cfg['base'].rstrip('/')
    # 不把视觉缩放编码进 URL；size=0 只是生成时的选项。
    safe = "._+-!~()*,:@;$&"
    icons = []
    for r in sorted(group, key=lambda r: r['target'].casefold()):
        output_name = r['target'].rsplit('/', 1)[-1]
        parts = r['target'].split('/')
        url = base + '/' + '/'.join(quote(segment, safe=safe) for segment in parts)
        icons.append({'name': output_name, 'url': url})
    return manifest_name(folder), {'name': title, 'icons': icons}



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
        # 嵌套子目录仍属于其顶层来源文件夹；根目录的图片单独进入根目录清单。
        folder = parent.split('/', 1)[0] if parent != '.' else '.'
        r['manifest_root'] = folder
        out = release / r['target']; out.parent.mkdir(parents=True, exist_ok=True); os.link(work / 'stage' / r['target'], out)
    grouping = {}
    for r in rows:
        grouping.setdefault(r['manifest_root'], []).append(r)
    cfg = work_arguments(args.config)
    json_root = cfg['manifest_dir']
    # 指定渠道时只将 JSON 放在 web/<渠道>/，候选目录 release 仍然是图片目录。
    if not json_root:
        raise ValueError('work_arguments 未返回渠道配置')
    manifests = target if json_root == '.' else ROOT.parent / 'web' / json_root
    if manifests != target and (manifests.is_relative_to(target) or target.is_relative_to(manifests)):
        raise ValueError('图片目录与 JSON 目录不能互相包含')
    separate_stage = work / 'manifest-stage'
    if separate_stage.exists():
        if separate_stage.is_symlink() or not separate_stage.is_dir():
            raise ValueError('清单暂存目录不安全')
        shutil.rmtree(separate_stage)
    if manifests != target:
        separate_stage.mkdir()
    staging_manifests = separate_stage if manifests != target else release
    for folder, group in grouping.items():
        name, manifest = manifest_for(group, folder, cfg)
        if (staging_manifests / name).exists():
            raise ValueError(f'重复 JSON 文件名：{name}（根目录图标用 dist.json；请避免同时存在名为 dist 的顶层文件夹）')
        (staging_manifests / name).write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    env = os.environ.copy()
    env.update(ICON_PROXY_TARGET=str(release), ICON_PROXY_JSON_TARGET=str(staging_manifests), ICON_PROXY_VERIFIED_SOURCE=str(source), ICONSET_DIR='.', ICON_BASE_URL=cfg['base'], PATH_SEGMENT_PREFIX=cfg['prefix'], WEBP_MAX_SIDE=cfg['max_side'], ICON_PROXY_VERIFY_PIXELS='0')
    env.pop('VERIFY_PIXELS', None)
    checked = subprocess.run([sys.executable, str(ROOT / 'lib' / 'verify.py')], env=env, stdin=subprocess.DEVNULL)
    if checked.returncode:
        raise ValueError('发布预检未通过；旧 dist 未改动')
    # 先准备清单候选并检查目录条件，之后才动图片目录。
    public_stage = work / 'manifest-release'
    manifest_backup = work / 'manifest-rollback'
    if manifests != target:
        if manifests.is_symlink() or (manifests.exists() and not manifests.is_dir()):
            raise ValueError(f'JSON 目标必须是独立目录：{manifests}')
        if public_stage.exists():
            if public_stage.is_symlink() or not public_stage.is_dir():
                raise ValueError('清单发布临时目录不安全')
            shutil.rmtree(public_stage)
        public_stage.mkdir()
        for f in sorted(staging_manifests.iterdir()):
            (public_stage / f.name).write_bytes(f.read_bytes())
        if manifest_backup.exists() or manifest_backup.is_symlink():
            raise ValueError('清单发布备份路径已存在')
    backup = target.parent / (target.name + '.icon-proxy-old-' + work.name)
    if backup.exists():
        raise ValueError(f'旧版目录已经存在：{backup}')
    published = False
    moved_manifests = False
    if target.exists():
        if target.is_symlink() or not target.is_dir():
            raise ValueError('dist 必须是独立目录')
        os.rename(target, backup)
    try:
        os.rename(release, target)
        published = True
        if manifests != target:
            # 目标目录是渠道内 JSON，仅替换此目录；相邻渠道内容不受影响。
            manifests.parent.mkdir(parents=True, exist_ok=True)
            if manifests.exists():
                os.rename(manifests, manifest_backup)
            moved_manifests = True
            os.rename(public_stage, manifests)
            moved_manifests = False
    except BaseException:
        if moved_manifests and manifest_backup.exists() and not manifests.exists():
            os.rename(manifest_backup, manifests)
        if published and not os.path.samefile(target, release):
            shutil.rmtree(target)
        if backup.exists():
            os.rename(backup, target)
        raise
    for leftover in (backup, manifest_backup):
        if leftover.exists():
            shutil.rmtree(leftover)
    source_info = f'；JSON 目录：{manifests}' if manifests != target else ''
    print(f'完成：{len(rows)} 个图标，{len(grouping)} 个 JSON，目标 {target}{source_info}。')
    print(f'图片格式：WebP；URL 前缀：{cfg["base"]}')
    if cfg['base'].startswith('https://raw.githubusercontent.com/Koolson/Qure/master'):
        if (ROOT.parent/'scripts'/'config.sh').read_text()==(args.config.read_text()):
            print('注意：默认 ICON_BASE_URL 仍指向 Qure 上游；正式托管前请在 config 中改为你的实际 baseURL。')


if __name__=='__main__':
    try: main()
    except (OSError,ValueError,KeyError,json.JSONDecodeError) as e:print(f'发布失败：{e}',file=sys.stderr);raise SystemExit(1)
