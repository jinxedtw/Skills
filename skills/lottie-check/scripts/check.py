"""Read-only Lottie delivery audit. Python 3.9+, no network or third-party packages."""
import argparse
import base64
import json
import math
import struct
import sys
import zlib
from collections import Counter
from pathlib import Path

UNIT = 1024 * 1024 / 4


def dimensions(data):
    # Check image headers without inflating large bitmaps.
    if data.startswith(b'\x89PNG\r\n\x1a\n'):
        if data[8:16] != b'\0\0\0\rIHDR' or not data.endswith(b'IEND\xaeB`\x82'):
            raise ValueError('PNG 文件不完整')
        pos, pixels = 8, False
        while pos + 12 <= len(data):
            length = int.from_bytes(data[pos:pos+4], 'big')
            end = pos + 8 + length
            if end+4 > len(data) or zlib.crc32(data[pos+4:end]) != int.from_bytes(data[end:end+4], 'big'):
                raise ValueError('PNG 数据校验失败')
            pixels |= data[pos+4:pos+8] == b'IDAT' and length > 0
            pos = end + 4
        if pixels and pos == len(data):
            return struct.unpack_from('>II', data, 16)
    if data.startswith(b'\xff\xd8') and b'\xff\xd9' in data:
        pos = 2
        while pos < len(data) and data[pos] == 255:
            while pos < len(data) and data[pos] == 255:
                pos += 1
            if pos + 3 > len(data):
                break
            marker = data[pos]
            size = int.from_bytes(data[pos+1:pos+3], 'big')
            if size < 2 or pos + 1 + size > len(data) or marker in (0xda, 0xd9):
                break
            if marker in (192,193,194,195,197,198,199,201,202,203,205,206,207) and size >= 8:
                h, w = struct.unpack_from('>HH', data, pos+4)
                return w, h
            pos += size + 1
    raise ValueError('图片无效或格式未支持，仅核验 PNG/JPEG')


def read_image(a, folder, issues):
    src = a.get('p')
    if not isinstance(src, str) or not src:
        raise ValueError('缺少图片路径或数据')
    if src.startswith('data:'):
        head, sep, raw = src.partition(',')
        if not sep or not head.startswith('data:image/') or not head.endswith(';base64'):
            raise ValueError('内嵌图片格式错误')
        data = base64.b64decode(''.join(raw.split()), validate=True)
    else:
        issues.append('外部图需内嵌')
        file = (folder / (a.get('u') or '') / src).resolve()
        if not file.is_relative_to(folder) or not file.is_file() or file.stat().st_size > 64*1024**2:
            raise ValueError('外部图缺失、超出交付目录或文件过大')
        data = file.read_bytes()
    w, h = dimensions(data)
    if min(w, h) < 1:
        raise ValueError('图片尺寸无效')
    if (w,h) != (a.get('w'), a.get('h')):
        issues.append('声明尺寸不符，请重新链接')
    return w, h


def inspect_file(file, direct, args):
    expected = direct or file.stem.lower().endswith(('_anim', 'lottie'))
    try:
        data = json.loads(file.read_text(encoding='utf-8-sig'))
    except (OSError, ValueError, RecursionError):
        print('未核实', file, 'JSON 无法读取或解析')
        return '未核实'
    if not isinstance(data, dict) or 'layers' not in data:
        if not expected and not (isinstance(data,dict) and 'fr' in data and 'assets' in data):
            return None
        raise ValueError('未找到 Lottie 图层')
    if not expected and not any(k in data for k in ('v','fr','assets','ip','op')):
        return None
    assets = data.get('assets', [])
    if not isinstance(assets, list) or not isinstance(data['layers'], list):
        raise ValueError('素材或图层列表格式错误')
    refs, ids, errors, images = {}, set(), [], []
    for comp in [data] + assets:
        for layer in comp.get('layers', []):
            if layer.get('ty') == 2:
                refs[str(layer.get('refId',''))] = str(layer.get('nm',''))[:70]
            if layer.get('ty') == 0 and not any('layers' in x and x.get('id') == layer.get('refId') for x in assets):
                errors.append('缺失预合成 '+str(layer.get('refId'))[:70])
    for i, a in enumerate(assets):
        if 'layers' in a or a.get('t') == 3 or ('p' not in a and str(a.get('id')) not in refs):
            continue
        key = str(a.get('id',''))
        name = (key[:60] or f'assets[{i}]') + ' ' + (refs.get(key) or str(a.get('nm',''))[:70])
        issues = []
        if not key or key in ids:
            issues.append('图片 ID 缺失或重复')
        ids.add(key)
        try:
            w,h = read_image(a, file.resolve().parent, issues)
        except (ValueError, OSError, TypeError, RuntimeError) as exc:
            errors.append(name+' '+str(exc)[:130])
            continue
        if max(w,h) > args.edge:
            issues.append('长边超限')
        images.append((name,w,h,issues))
    for ref in refs.keys()-ids:
        errors.append('图层缺少图片素材 '+ref[:60]+' '+refs[ref])
    total = sum(w*h for _,w,h,_ in images)/UNIT
    cap = lambda w,h: min(1, args.edge/max(w,h))
    capped = sum(w*h*cap(w,h)**2 for _,w,h,_ in images)/UNIT
    factor = math.sqrt(args.target/capped) if capped > args.target else 1
    status = '需修改' if total > args.budget or any(x[3] for x in images) else '建议优化' if total > args.target else '通过'
    if errors:
        status = '未核实'
    print(f'[{status}] {file}  已读 {len(images)} 张  {"至少 " if errors else ""}{total:.3f} MiB',
          '合计超限' if total > args.budget else '')
    for err in errors:
        print('  !',err)
    for name,w,h,issues in sorted(images,key=lambda x:-x[1]*x[2]):
        scale = cap(w,h)*factor
        if args.details or issues or scale < 1:
            tip = f'建议 {max(1,int(w*scale))}×{max(1,int(h*scale))} px' if scale < 1 else ''
            print(' ',name, f'{w}×{h} px  {w*h/UNIT:.3f} MiB', '，'.join(issues), tip)
    return status


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('paths',nargs='+',type=Path)
    p.add_argument('--edge',type=int,default=1024)
    p.add_argument('--budget',type=float,default=20)
    p.add_argument('--target',type=float,default=12)
    p.add_argument('--details',action='store_true')
    args = p.parse_args()
    if args.edge < 1 or not 0 < args.target <= args.budget < math.inf:
        p.error('需要正数，且 target ≤ budget')
    print(f'原图估算  长边 ≤ {args.edge} px  建议 ≤ {args.target:g} MiB  上限 {args.budget:g} MiB')
    files, counts = {}, Counter()
    for path in args.paths:
        if path.is_dir():
            for f in sorted(path.rglob('*')):
                if f.suffix.lower() == '.json' and not f.is_symlink() and f.is_file():
                    files.setdefault(f.resolve(),False)
        else:
            files[path.resolve()] = True
    for file,direct in files.items():
        try:
            status = inspect_file(file,direct,args)
        except (ValueError, TypeError, AttributeError, RecursionError) as exc:
            status = '未核实'
            print('[未核实]',file,str(exc)[:130])
        if status:
            counts[status]+=1
    if not counts:
        print('未找到 Lottie JSON')
        return 2
    print('汇总', '  '.join(f'{k} {counts[k]}' for k in ('通过','建议优化','需修改','未核实')))
    return int(bool(counts['需修改'] or counts['未核实']))


if __name__ == '__main__':
    sys.exit(main())
