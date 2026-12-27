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


def manifest_for(group, root_name, cfg, base_url=None):
    # 交付名 = 来源名仅替换扩展名；冲突使用显式后缀，不依靠大小写区分。
    prefix = cfg['prefix']
    folder = root_name
    title = prefix + ('' if folder == '.' else folder)
    base = (cfg['base'] if base_url is None else base_url).rstrip('/')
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
    if (work/'source.sha256').read_text().strip().partition('-')[0]!=source_digest(source):raise ValueError('源目录与转换校验时不同；不发布')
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
    # 环境参数只选出本次发布的渠道；配置里登记的其它渠道只提供 URL 映射。
    configured_bases = cfg['channel_bases'] or {json_root: cfg['base']}
    selected_names = cfg.get("channel_names")
    selected = list(dict.fromkeys(x for x in selected_names if x)) if selected_names is not None else []
    if json_root == '.' and selected_names is None:
        channel_bases = {'.': cfg['base']}
    else:
        if selected_names is None:
            selected = [json_root] if json_root != '.' else []
        if not selected:
            raise ValueError('未选择生成渠道；请设置 JSON_DIR 或指定 --channel')
        channel_bases = {}
        for channel in selected:
            base_url = configured_bases.get(channel, cfg['base'] if channel == json_root else None)
            if base_url is None:
                raise ValueError(f'选择的渠道 {channel} 未在 ICON_CHANNEL_<渠道>_BASE_URL 中配置图片地址')
            channel_bases[channel] = base_url
    generated = []
    for channel, base_url in sorted(channel_bases.items()):
        if channel == '.':
            channel_manifests = target
        else:
            channel_manifests = ROOT.parent / 'web' / channel
            if channel_manifests.resolve() == target or channel_manifests.resolve() in target.parents or target in channel_manifests.resolve().parents:
                raise ValueError(f'渠道 {channel} 的 JSON 目录与 dist 或源目录重叠')
        local_stage = work / ('manifest-stage-' + channel)
        if local_stage.exists():
            if local_stage.is_symlink() or not local_stage.is_dir():
                raise ValueError(f'渠道 {channel} 的清单暂存目录不安全')
            shutil.rmtree(local_stage)
        if channel_manifests != target:
            local_stage.mkdir()
        staging_manifests = local_stage if channel_manifests != target else release
        for folder, group in grouping.items():
            name, manifest = manifest_for(group, folder, cfg, base_url=base_url)
            if (staging_manifests / name).exists():
                raise ValueError(f'{channel}: 重复 JSON 文件名：{name}（根目录图标用 dist.json；请避免同时存在名为 dist 的顶层文件夹）')
            (staging_manifests / name).write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        env = os.environ.copy()
        env.update(ICON_PROXY_TARGET=str(release), ICON_PROXY_JSON_TARGET=str(staging_manifests), ICON_PROXY_VERIFIED_SOURCE=str(source), ICONSET_DIR='.', ICON_BASE_URL=base_url, PATH_SEGMENT_PREFIX=cfg['prefix'], WEBP_MAX_SIDE=cfg['max_side'], WEBP_SVG_MIN_SIZE=cfg['svg_min_size'], ICON_PROXY_VERIFY_PIXELS='0')
        env.pop('VERIFY_PIXELS', None)
        checked = subprocess.run([sys.executable, str(ROOT / 'lib' / 'verify.py')], env=env, stdin=subprocess.DEVNULL)
        if checked.returncode:
            raise ValueError(f'渠道 {channel} 清单发布预检未通过；旧 dist 和其他渠道未改动')
        generated.append((channel, channel_manifests, staging_manifests, base_url))
    # 仅生成的同名文件属于替换集合；渠道里手工 JSON/子目录不因重新发布被删除。
    generated_names = {manifest_name(folder) for folder in grouping}
    fixed_channel_files = {}
    fixed_symlinks = {}
    for channel, channel_manifests, *_ in generated:
        if channel_manifests != target and channel_manifests.is_dir():
            fixed_channel_files[channel] = tuple(sorted(p for p in channel_manifests.iterdir() if p.name not in generated_names))
            fixed_symlinks[channel] = {p.name: p.readlink() for p in channel_manifests.iterdir() if p.name not in generated_names and p.is_symlink()}
    # 预检和置换候选全部就绪后再换入，不让未配置渠道、挂载的 JSON 目录或相邻渠道被清掉。
    prepared = []
    for channel, channel_manifests, staging_manifests, base_url in generated:
        public_stage = work / ('manifest-release-' + channel)
        backup_manifests = work / ('manifest-rollback-' + channel)
        if channel_manifests != target:
            if channel_manifests.is_symlink() or (channel_manifests.exists() and not channel_manifests.is_dir()):
                raise ValueError(f'{channel} 的 JSON 目标必须是新的真实目录，不能指向 dist 或软链接')
            if public_stage.exists():
                if public_stage.is_symlink() or not public_stage.is_dir():
                    raise ValueError(f'渠道 {channel} 的清单候选目录不安全')
                shutil.rmtree(public_stage)
            public_stage.mkdir()
            for f in sorted(staging_manifests.iterdir()):
                (public_stage / f.name).write_bytes(f.read_bytes())
            for preserved in fixed_channel_files.get(channel, ()):
                if preserved.name not in {p.name for p in staging_manifests.iterdir()}:
                    if preserved.is_symlink():
                        (public_stage / preserved.name).symlink_to(fixed_symlinks[channel][preserved.name])
                    elif preserved.is_file():
                        shutil.copy2(preserved, public_stage / preserved.name)
                    else:
                        shutil.copytree(preserved, public_stage / preserved.name, symlinks=True)
            if backup_manifests.exists() or backup_manifests.is_symlink():
                raise ValueError(f'渠道 {channel} 的清单备份路径已存在')
        prepared.append((channel, channel_manifests, public_stage, backup_manifests, base_url))
    backup = target.parent / ('.' + target.name + '.icon-proxy-old-' + work.name)
    if backup.exists():
        raise ValueError(f'旧版目录已经存在：{backup}')
    if target.exists():
        if target.is_symlink() or not target.is_dir():
            raise ValueError('dist 必须是独立目录')
        os.rename(target, backup)
    installed = []
    installed_paths = set()
    try:
        os.rename(release, target)
        for channel, channel_manifests, public_stage, backup_manifests, base_url in prepared:
            if channel_manifests == target:
                continue
            channel_manifests.parent.mkdir(parents=True, exist_ok=True)
            installed.append((channel_manifests, backup_manifests))
            if channel_manifests.exists():
                os.rename(channel_manifests, backup_manifests)
        for _, channel_manifests, public_stage, backup_manifests, _ in prepared:
            if channel_manifests != target:
                os.rename(public_stage, channel_manifests)
                installed_paths.add(channel_manifests)
    except BaseException:
        # 只删本次刚装入或刚移开的渠道，不删除未涉及其它的内容。
        for channel_manifests, backup_manifests in reversed(installed):
            if channel_manifests in installed_paths:
                shutil.rmtree(channel_manifests)
            if backup_manifests.exists():
                os.rename(backup_manifests, channel_manifests)
        if target.exists():
            shutil.rmtree(target)
        if backup.exists():
            os.rename(backup, target)
        raise
    for backup_manifests in (work / ('manifest-rollback-' + channel) for channel, *_ in generated):
        if backup_manifests.exists():
            shutil.rmtree(backup_manifests)
    if backup.exists():
        # 只清理独立输出图片目录的旧版；源图片根在 icon/ 或用户路径时绝不动它。
        source_resolved = source.resolve()
        target_resolved = target.resolve()
        if target_resolved != source_resolved and target_resolved not in source_resolved.parents and source_resolved not in target_resolved.parents:
            shutil.rmtree(backup)
    channels = ', '.join(channel for channel, *_ in prepared)
    print(f'完成：{len(rows)} 张图片；每渠道 {len(grouping)} 个 JSON，共 {len(grouping) * len(prepared)} 份。')
    print(f'图片目录：{target}；JSON 渠道：{channels}')
    for channel, channel_manifests, _, _, base_url in prepared:
        print(f'  {channel} → {channel_manifests}；URL 前缀：{base_url}')
    if cfg['base'].startswith('https://raw.githubusercontent.com/Koolson/Qure/master'):
        if (ROOT.parent/'scripts'/'config.sh').read_text()==(args.config.read_text()):
            print('注意：默认 ICON_BASE_URL 仍指向 Qure 上游；正式托管前请在 config 中改为你的实际 baseURL。')


if __name__=='__main__':
    try: main()
    except (OSError,ValueError,KeyError,json.JSONDecodeError) as e:print(f'发布失败：{e}',file=sys.stderr);raise SystemExit(1)
