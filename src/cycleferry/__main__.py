import argparse
import json
import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from .desk import SearchDesk
from .server import serve
from .settings import default_sample, disturbance_sample, read
from .storage import Fault
from .boarding_rules.contracts import Reader


def emit(outcome):
    print(json.dumps(outcome, ensure_ascii=False, allow_nan=False, indent=2, sort_keys=True))


def replay(dirty):
    initial = read(default_sample())
    wave = read(disturbance_sample())
    reader = Reader.decode(initial['reader'])
    with TemporaryDirectory(prefix='cycleferry-') as directory:
        database = Path(directory) / 'stock.sqlite3'
        desk = SearchDesk(database, clock=lambda: wave['clock'])
        desk.seed()
        first = desk.query(initial['query'], reader)
        if not dirty:
            return first
        journal = [desk.apply(action['action'], action['payload']) for action in wave['steps']]
        reopened = SearchDesk(database, clock=lambda: wave['clock'])
        after = reopened.query(wave['query'], reader)
        try:
            reopened.receipt(first['id'], reader)
        except Fault as error:
            ticket = error.reason
        else:
            ticket = 'CURRENT'
        return {'before': first, 'changes': journal, 'after_reopen': after, 'previous_receipt': ticket}


def parser():
    root = argparse.ArgumentParser(description='骑行渡口通告增量发布')
    root.add_argument('--db', default=os.environ.get('SERVICE_DB', 'state/register.sqlite3'))
    tasks = root.add_subparsers(dest='action', required=True)
    seed = tasks.add_parser('seed', help='初始化各业务登记册')
    seed.add_argument('--file', type=Path)
    demo = tasks.add_parser('demo', help='运行仓内工作样例')
    demo.add_argument('--dirty', action='store_true', help='包含坏行、规则切换和重新打开数据库')
    query = tasks.add_parser('find-sailing', help='可携自行车的渡船班次及登船码头')
    query.add_argument('--file', required=True, type=Path)
    query.add_argument('--reader', help='本机运维查询使用的身份文件')
    query.add_argument('--use-sample-reader', action='store_true')
    receipt = tasks.add_parser('receipt', help='回读仍有效的回执')
    receipt.add_argument('identifier')
    receipt.add_argument('--reader')
    receipt.add_argument('--use-sample-reader', action='store_true')
    editions = tasks.add_parser('editions', help='查看登记册版本')
    editions.add_argument('--channel')
    for action in ('stage', 'publish', 'cancel', 'rollback'):
        command = tasks.add_parser(action, help=f'读取 JSON 后执行 {action}')
        command.add_argument('--file', required=True, type=Path)
    server = tasks.add_parser('serve', help='运行 HTTP JSON 服务')
    server.add_argument('--host', default='127.0.0.1')
    server.add_argument('--port', type=int, default=8000)
    server.add_argument('--seed', action='store_true')
    return root


def selected_reader(args):
    if args.reader:
        return Reader.decode(read(args.reader))
    if args.use_sample_reader:
        return Reader.decode(read(default_sample())['reader'])
    return Reader()


def main():
    args = parser().parse_args()
    action = args.action
    try:
        if action == 'demo':
            emit(replay(args.dirty))
            return 0
        desk = SearchDesk(args.db)
        if action == 'serve':
            if args.seed:
                desk.seed()
            serve(desk, args.host, args.port)
            return 0
        if action == 'seed':
            result = desk.seed(args.file)
        elif action == 'find-sailing':
            result = desk.query(read(args.file), selected_reader(args))
        elif action == 'receipt':
            result = desk.receipt(args.identifier, selected_reader(args))
        elif action == 'editions':
            result = desk.editions(args.channel)
        else:
            result = desk.apply(action, read(args.file))
        emit(result)
    except Fault as error:
        print(json.dumps({'error': error.reason, 'message': str(error)}, ensure_ascii=False), file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
