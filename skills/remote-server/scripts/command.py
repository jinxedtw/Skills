"""Resolve one explicit command without opening the registry or connecting."""
import json
import sys

ALIASES = dict(列表='list', 历史='history', 初始化='init',
               发包='pack', 打包='pack', 检查='check', 配置='config', 签名='sign', 帮助='help')


def normalize(tokens):
    words = list(tokens)
    if words[:1] == ['$remote-server']:
        words.pop(0)
    for i, word in enumerate(words[:2]):
        if word in ('build', 'preview', 'review', 'open', 'install', '打开', '安装'):
            return ['help']
        cmd = ALIASES.get(word, word)
        if cmd in ALIASES.values():
            return [cmd, *words[:i], *words[i+1:]]
    return ['help'] if words else ['init']


if __name__ == '__main__':
    print(json.dumps(normalize(sys.argv[1:]), ensure_ascii=False))
