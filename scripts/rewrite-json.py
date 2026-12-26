#!/usr/bin/env python3
"""离线批量更新 JSON 的 baseURL、图标集路径和清单文件名。只写 JSON，不读取图片或启动转换。"""
import argparse
from dataclasses import dataclass
import fcntl
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
from urllib.parse import quote, unquote, urlsplit

SAFE_PATH = "._~-!$()*,:@;"
SAFE_KEY = "abcdefghijklmnopqrstuvwxyz0123456789-_"


class RewriteError(ValueError):
    pass


@dataclass
class Item:
    path: Path
    raw: bytes
    obj: dict


@dataclass
class Change:
    source: Path
    destination: Path
    original: bytes
    content: bytes


def validate_base(value):
    if not isinstance(value, str) or not value or value != value.strip() or any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise RewriteError("ICON_BASE_URL 不能为空，不能含空白或控制字符")
    if value.endswith("/") or any(c in value for c in "?#\\%"):
        raise RewriteError(f"ICON_BASE_URL 不能以 / 结尾或包含 # ? \\ %：{value!r}")
    u = urlsplit(value)
    if u.netloc:
        if u.scheme.lower() not in {"http", "https"} or not u.hostname:
            raise RewriteError(f"仅支持 http(s)、站内路径或相对 baseURL：{value!r}")
        try:
            port = u.port
        except ValueError as exc:
            raise RewriteError(f"URL 端口无效：{value!r}") from exc
        if port is not None and not 0 < port < 65536:
            raise RewriteError(f"URL 端口无效：{value!r}")
        segments = u.path[1:].split("/") if u.path else []
    elif u.scheme or value.startswith("//") or ":" in value.partition("/")[0]:
        raise RewriteError(f"相对 baseURL 请用 assets、/assets 或完整 URL：{value!r}")
    else:
        segments = value[1:].split("/") if value.startswith("/") else value.split("/")
    if any(segment in {"", ".", ".."} for segment in segments):
        raise RewriteError(f"baseURL 路径不能含空段、. 或 ..：{value!r}")
    return value


def validate_folder(value):
    # 显式值用于旧 JSON 的兼容重写；普通构建不再读取固定目录。
    if value == ".":
        return value
    if not isinstance(value, str) or not value or value != value.strip() or any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise RewriteError("图标集 URL 前缀目录不能为空或含空白、控制字符")
    if any(c in value for c in "?#\\%") or value.startswith("/") or value.endswith(("/", "/.", "/..")):
        raise RewriteError(f"图标集 URL 前缀目录必须为不含 # ? \\ % 的相对路径：{value!r}")
    if any(segment in {"", ".", ".."} for segment in value.split("/")):
        raise RewriteError(f"图标集 URL 前缀目录不能含空段、. 或 ..：{value!r}")
    return value


def url_parts(value, *, base):
    u = urlsplit(value)
    if u.query or u.fragment:
        raise RewriteError(f"URL 不应含查询或锚点：{value!r}")
    netloc = u.netloc
    if netloc:
        if u.scheme.lower() not in {"http", "https"} or not u.hostname:
            raise RewriteError(f"只支持 http(s) 或相对 URL：{value!r}")
        try:
            port = u.port
        except ValueError as exc:
            raise RewriteError(f"URL 端口无效：{value!r}") from exc
        if port is not None and not 0 < port < 65536:
            raise RewriteError(f"URL 端口无效：{value!r}")
        origin = (u.scheme.lower(), u.hostname, port or 0)
        if u.path and not u.path.startswith("/"):
            raise RewriteError(f"URL path 必须从 / 开始：{value!r}")
        raw = u.path[1:].split("/") if u.path else []
    else:
        if u.scheme:
            raise RewriteError(f"URL 没有主机：{value!r}")
        origin = None
        raw = u.path.split("/")
        if base and value.startswith("/"):
            raw = raw[1:]
    try:
        parts = tuple(unquote(segment, errors="strict") for segment in raw)
    except UnicodeError as exc:
        raise RewriteError(f"UTF-8 百分号编码无效：{value!r}") from exc
    if any(segment in {"", ".", ".."} for segment in parts):
        raise RewriteError(f"URL 路径不能含空段、. 或 ..：{value!r}")
    return origin, parts


def encode(parts):
    # 和发布器一致：+ 是路径字符；保留至安全字符，以免已有原始资源地址失效。
    return "/".join(quote(part, safe="._+-!~()*,:@;$&") for part in parts)


def file_key(title):
    return "".join(c if c in SAFE_KEY else "_" + c.encode("utf-8").hex().upper() for c in title) + ".json"


def load_docs(root):
    docs = []
    for path in sorted(root.iterdir()):
        if path.is_symlink() and path.suffix == ".json":
            raise RewriteError(f"清单必须是实际文件，不能是软链接：{path.name}")
        if path.name.startswith(".") or path.suffix != ".json":
            continue
        if path.is_symlink() or not stat.S_ISREG(path.lstat().st_mode):
            raise RewriteError(f"清单必须为普通的实际文件：{path.name}")
        raw = path.read_bytes()
        try:
            obj = json.loads(raw.decode("utf-8"))
        except (UnicodeError, ValueError) as exc:
            raise RewriteError(f"JSON 无法解析：{path.name}：{exc}") from exc
        if not isinstance(obj, dict) or not isinstance(obj.get("name"), str) or not obj["name"] or not isinstance(obj.get("icons"), list) or not obj["icons"]:
            raise RewriteError(f"JSON 应有字符串 name 和非空 icons 数组：{path.name}")
        if not set(obj) <= {"name", "icons", "description"} or ("description" in obj and not isinstance(obj["description"], str)):
            raise RewriteError(f"清单只支持 name、icons 及可选字符串 description：{path.name}")
        seen = set()
        for icon in obj["icons"]:
            if not isinstance(icon, dict) or not all(isinstance(icon.get(k), str) and icon[k] for k in ("name", "url")):
                raise RewriteError(f"条目应有非空字符串 name/url：{path.name}")
            name, url = icon["name"], icon["url"]
            if "/" in name or name in {".webp", "..webp"} or not name.endswith(".webp") or any(ord(c) < 32 or ord(c) == 127 for c in name):
                raise RewriteError(f"图片文件名不受支持：{path.name}：{name!r}")
            _, parts = url_parts(url, base=False)
            if not parts or parts[-1] != name or any(p in {"", ".", ".."} for p in parts):
                raise RewriteError(f"URL 的最后一段不是图标 name，或路径含空、.、..：{path.name}：{name!r}")
            if (name, parts) in seen:
                raise RewriteError(f"清单有重复的图片 URL：{path.name}")
            seen.add((name, parts))
        docs.append(Item(path, raw, obj))
    return docs


def inferred_layout(root, docs):
    """从实际发布的 JSON 反推 URL 根，仅用于没有显式旧 URL 的迁移。"""
    if not docs:
        raise RewriteError(f"目录里没有可迁移的 JSON：{root}")
    views = set()
    for path, doc in docs:
        if path.parent == root and path.stem == "dist":
            folder = "."
        elif path.parent == root:
            folder = path.stem
        else:
            folder = path.parent.relative_to(root).parts[0]
        for icon in doc["icons"]:
            name = icon["name"]
            if not isinstance(name, str) or not isinstance(icon.get("url"), str):
                raise RewriteError(f"现有清单的图标属性无效：{path.relative_to(root)}/{name}")
            origin, parts = url_parts(icon["url"], base=False)
            if not parts or parts[-1] != name:
                raise RewriteError(f"现有清单的 URL 最后一段不是图标 name：{path.relative_to(root)}/{name}")
            top = path.parent.relative_to(root).parts[0] if path.parent != root else folder
            # URL 实际对应到文件；再检查该文件是否由这一份清单管理。根目录与嵌套图片都支持。
            possible = []
            for cut in range(1, len(parts)):
                rel = tuple(parts[cut:])
                candidate = root.joinpath(*rel)
                if not candidate.is_file() or candidate.is_symlink() or candidate.name != name:
                    continue
                if path.parent != root:
                    # 这一旧形式没有可靠可反推的目录名；保留显式路径迁移。
                    raise RewriteError(f"无法从非规范的旧清单 {path.relative_to(root)} 自动推断 URL 前缀；请明确给出 REWRITE_OLD_BASE_URL 和 REWRITE_OLD_ICONSET_DIR")
                if len(rel) == 1:
                    # 根级图片只可能属于根清单；dist 同时是一个目录时，dist.json 仍约定为根清单。
                    matches_owner = path.stem in {".", "dist"}
                else:
                    matches_owner = rel[0] == path.stem or (path.stem == folder and root.joinpath(rel[0]).is_dir())
                if matches_owner:
                    possible.append((cut, rel))
            if not possible:
                raise RewriteError(f"URL 对应了别的图标集或文件不存在：{path.relative_to(root)}/{name}；请明确指定 REWRITE_OLD_BASE_URL 和 REWRITE_OLD_ICONSET_DIR")
            cut, rel = min(possible, key=lambda item: len(item[1]))
            views.add((origin, parts[:cut]))
    if len(views) != 1:
        raise RewriteError(f"现有 JSON 使用不同的旧 URL 前缀，无法默认统一重写；请逐份或明确指定 REWRITE_OLD_BASE_URL：{len(views)} 种")
    origin, common = next(iter(views))
    if origin is None:
        missing_slash = any(url["url"].startswith("/") for _, doc in docs for url in doc["icons"])
        if not common:
            raise RewriteError("现有 URL 没有足够信息反推旧 ICON_BASE_URL，请明确指定 REWRITE_OLD_BASE_URL 和 REWRITE_OLD_ICONSET_DIR")
        root_base = ("/" if missing_slash else "") + encode(common)
    else:
        scheme, host, port = origin
        hostname = f"[{host}]" if ":" in host else host
        root_base = f"{scheme}://{hostname}{f':{port}' if port else ''}" + ("/" + encode(common) if common else "")
    return root_base, "."


def rewrite(root, old_base, old_folder, base, folder, prefix, renamed):
    new_b = validate_base(base)
    new_s = validate_folder(folder)
    new_origin, new_path = url_parts(new_b + "/placeholder", base=True)
    new_set = () if new_s == "." else tuple(new_s.split("/"))
    docs = load_docs(root)
    old_docs = []
    for item in docs:
        old_docs.append((item.path, item.obj))
    if old_base is None:
        old_b, old_s = inferred_layout(root, old_docs)
    else:
        old_b = validate_base(old_base)
        old_s = "." if old_folder is None else validate_folder(old_folder)
    old_origin, old_path = url_parts(old_b + "/placeholder", base=True)
    old_common = old_path[:-1]
    if old_base is not None and old_s != ".":
        old_common += tuple(old_s.split("/"))
    if old_origin and not new_origin:
        raise RewriteError("旧条目使用带主机的 URL，新 baseURL 不能改为不含主机的路径")
    if (not old_origin and old_b.startswith("/")) != (not new_origin and new_b.startswith("/")):
        raise RewriteError("站内根路径 / 与无前导 / 的相对路径不能混用")
    if renamed is not None and (not renamed or renamed in {".", ".."} or any(c in renamed for c in "/\\?\r\n\0")):
        raise RewriteError("REWRITE_RENAME_SET 只能是单个非空图标集目录名")
    if prefix is not None and any(c in prefix for c in "/\\?\r\n\0"):
        raise RewriteError("REWRITE_PREFIX 不能含路径分隔符、问号、反斜杠或控制字符")
    records = []
    for item in docs:
        seen_roots = set()
        for icon in item.obj["icons"]:
            origin, parts = url_parts(icon["url"], base=False)
            if origin != old_origin or parts[:len(old_common)] != old_common:
                raise RewriteError(f"{item.path.name}/{icon['name']} 的 URL 不以旧 ICON_BASE_URL/ICONSET_DIR 开始")
            if len(parts) < len(old_common) + 2:
                raise RewriteError(f"{item.path.name}/{icon['name']} 的 URL 缺少图标集目录后的相对路径")
            seen_roots.add(parts[len(old_common)])
        if len(seen_roots) != 1:
            raise RewriteError(f"{item.path.name} 的条目来自不同的图标集，请拆成独立 JSON 再迁移")
        original = next(iter(seen_roots))
        new_group = original if renamed is None else renamed
        old_title = item.obj["name"]
        if old_base is None and renamed is None and prefix is None and new_s == ".":
            # 自动布局只迁移尚带编码名/前缀的 JSON 名，网络路径保持不变。
            if item.path != root / (original + ".json") and old_title == original:
                canonical = {"name": original, "icons": []}
                for icon in item.obj["icons"]:
                    _, parts = url_parts(icon["url"], base=False)
                    inside = parts[len(old_common) + 1:]
                    url = new_b + "/" + encode(new_set + (original,) + inside)
                    canonical["icons"].append({"name": icon["name"], "url": url})
                if "description" in item.obj:
                    canonical["description"] = item.obj["description"]
                data = (json.dumps(canonical, ensure_ascii=False, indent=2).replace('",\n      "url": "', '", "url": "') + "\n").encode("utf-8")
                records.append(Change(item.path, root / (original + ".json"), item.raw, data))
                continue
        if renamed is not None:
            if old_title != original:
                raise RewriteError(f"{item.path.name} 的 name={old_title!r} 不是旧图标集目录名；重命名图标集仅用于标准命名")
            new_title = new_group
            target = root / file_key(new_title)
        elif prefix is not None and prefix:
            if not old_title.endswith(original):
                raise RewriteError(f"{item.path.name} 的 name={old_title!r} 不能对应图标集目录 {original!r}；带有自定义后缀的清单不能自动改前缀")
            label_prefix = old_title[:-len(original)]
            new_title = prefix + original
            target = root / file_key(new_title)
        else:
            new_title = old_title
            target = item.path
        rows = []
        for icon in item.obj["icons"]:
            _, parts = url_parts(icon["url"], base=False)
            inside = parts[len(old_common):]
            if inside[0] != original:
                raise RewriteError(f"{item.path.name}/{icon['name']} 的图标集目录与同份清单中的其他条目不同")
            location = new_path + new_set + (new_group,) + inside[1:]
            if new_origin is None:
                url = encode(location)
                if new_b.startswith("/"):
                    url = "/" + url
                assert url_parts(url, base=False) == (None, location)
            else:
                # baseURL 可以带路径；urljoin 不用于拼接，因为不带末尾 / 的地址会被当作最后一个文件名。
                path_of_base = url_parts(new_b, base=True)[1]
                outside = new_set + (new_group,) + inside[1:]
                url = new_b + "/" + encode(outside)
                assert url_parts(url, base=False) == (new_origin, path_of_base + outside)
            rows.append({"name": icon["name"], "url": url})
        obj = {"name": new_title, "icons": rows}
        if "description" in item.obj:
            obj["description"] = item.obj["description"]
        data = (json.dumps(obj, ensure_ascii=False, indent=2).replace('",\n      "url": "', '", "url": "') + "\n").encode("utf-8")
        records.append(Change(item.path, target, item.raw, data))
    if len({c.destination for c in records}) != len(records):
        raise RewriteError("两个清单将写入同一文件名；请分别迁移或在副本中指定可区分的名称前缀，避免覆盖")
    known = {c.source for c in records}
    for c in records:
        if c.destination.exists() and c.destination not in known:
            raise RewriteError(f"目标已存在且不属于本次迁移：{c.destination.name}")
    return [c for c in records if c.source != c.destination or c.source.read_bytes() != c.content]


def save(root, planned):
    fd_lock = os.open(root / ".icon-proxy-json.lock", os.O_CREAT | os.O_RDWR, 0o600)
    with os.fdopen(fd_lock, "r+") as guard:
        fcntl.flock(guard, fcntl.LOCK_EX)
        for c in planned:
            if c.source.read_bytes() != c.original:
                raise RewriteError(f"清单在提交前已被其他进程变更：{c.source.name}")
        temporary = {}
        try:
            for c in planned:
                if c.destination.exists() and c.destination not in {x.source for x in planned}:
                    raise RewriteError(f"目标文件在提交前被占用：{c.destination.name}")
                fd, path = tempfile.mkstemp(prefix=".icon-proxy-json.", dir=root)
                temporary[c.destination] = Path(path)
                with os.fdopen(fd, "wb") as stream:
                    os.fchmod(stream.fileno(), stat.S_IMODE(c.source.stat().st_mode))
                    stream.write(c.content)
                    stream.flush()
                    os.fsync(stream.fileno())
            for c in planned:
                os.replace(temporary.pop(c.destination), c.destination)
                if c.source != c.destination:
                    c.source.unlink()
        finally:
            for p in temporary.values():
                p.unlink(missing_ok=True)
    (root / ".icon-proxy-json.lock").unlink(missing_ok=True)


def main():
    p = argparse.ArgumentParser(description="仅离线改已有 JSON 的 URL base、图标集路径和清单文件名；不处理图片")
    p.add_argument("--target", required=True)
    p.add_argument("--old-base-url", default=None, help="省略时从现有 JSON URL 自动推导旧公共前缀")
    p.add_argument("--old-iconset-dir", default=None, help="旧 URL 共用的目录（. 用空串表示不额外套目录）")
    p.add_argument("--base-url")
    p.add_argument("--iconset-dir", default=None, help="新 URL 共用目录（. 用空串表示从实际图标集目录开始）")
    p.add_argument("--old-prefix", default="")
    p.add_argument("--prefix", default=None)
    p.add_argument("--rename-set", default=None)
    p.add_argument("--rewrite-prefix", action="store_true", help="显式按 --prefix 重命名清单文件名和 name；给空值时用于去掉前缀")
    output_mode = p.add_mutually_exclusive_group()
    output_mode.add_argument("--dry-run", action="store_true", help="仅预览，不写文件")
    output_mode.add_argument("--apply", action="store_true", help="显式写入")
    args = p.parse_args()
    root = Path(args.target).resolve(strict=True)
    if not root.is_dir() or root.is_symlink():
        raise RewriteError(f"不是独立目录：{root}")
    old_base = None if args.old_base_url is None else validate_base(args.old_base_url)
    old_folder = None if args.old_iconset_dir is None else validate_folder(args.old_iconset_dir)
    if args.base_url is None and old_base is None:
        raise RewriteError("省略 REWRITE_BASE_URL 时需要明确给出 REWRITE_OLD_BASE_URL")
    base = validate_base(old_base if args.base_url is None else args.base_url)
    folder = "." if args.iconset_dir is None and old_base is None else (old_folder if args.iconset_dir is None else validate_folder(args.iconset_dir))
    prefix = args.prefix if args.rewrite_prefix else None
    if args.old_prefix:
        raise RewriteError("无需 REWRITE_OLD_PREFIX；要重命名前缀请设 REWRITE_RENAME_PREFIX=1 和 REWRITE_PREFIX")
    plans = rewrite(root, old_base, old_folder, base, folder, prefix, args.rename_set)
    if not plans:
        print("无需修改：JSON 的 URL、路径和清单文件名已符合目标设置。")
        return
    if args.dry_run:
        for c in plans:
            print(f"{c.source.name} → {c.destination.name}")
        print(f"预览：将更新 {len(plans)} 份 JSON；未写文件。")
        return
    # 不靠打印内容判断有没有实际写入；明确 --dry-run 才预览，其他默认执行。
    save(root, plans)
    print(f"已更新 {len(plans)} 份 JSON；图片未改动。")


if __name__ == "__main__":
    try:
        main()
    except RewriteError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        sys.exit(1)
