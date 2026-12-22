"""Shared Finder and Terminal entry point for FlockTrack."""
import argparse
import json
import live_status
import os
from pathlib import Path
import subprocess
import sys
import webbrowser


def choose_folder():
    script = '''
    try
        return POSIX path of (choose folder with prompt "选择观测照片文件夹（ARW、CR2、CR3）")
    on error number -128
        return ""
    end try'''
    output = subprocess.run(['/usr/bin/osascript', '-e', script], check=True,
                            capture_output=True, text=True).stdout.rstrip('\n')
    return Path(output) if output else None


def main(desktop=None):
    parser = argparse.ArgumentParser(prog='flocktrack', description='打开 FlockTrack 鸟群跟踪界面')
    parser.add_argument('folder', nargs='?', type=Path, help='RAW 照片目录，省略时打开空白工作区')
    if getattr(sys, 'frozen', False):
        from tool_install import ACTIONS
        parser.epilog = '应用管理（单独使用）  ' + ' ｜ '.join(f'{k} {v}' for k, v in ACTIONS.items())
    parser.add_argument('--no-browser', action='store_true', help='仅打印本机地址，不自动打开浏览器')
    group = parser.add_mutually_exclusive_group()
    group.add_argument('--list', action='store_true', help='列出本机运行实例和窗口')
    group.add_argument('--status', nargs='?', const='', metavar='ID', help='查询窗口状态，编号可省略')
    group.add_argument('--bind', metavar='ID', help='将当前 Orca 对话绑定到窗口')
    group.add_argument('--unbind', action='store_true', help='解除当前对话绑定')
    parser.add_argument('--window', metavar='ID', help='只操作指定窗口，不改变绑定')
    parser.add_argument('--date', metavar='DATE', help='拍摄日期 YYYY-MM-DD、today、yesterday、unknown、all')
    parser.add_argument('--stars', metavar='N', help='all 全部，0 未标星，1–5 至少 N 星，=N 仅 N 星')
    parser.add_argument('--clear', action='store_true', help='清除日期和星级条件')
    jump = parser.add_mutually_exclusive_group()
    jump.add_argument('--photo', metavar='NAME', help='按完整文件名定位照片')
    jump.add_argument('--nth', type=int, metavar='N', help='定位到筛选结果第 N 张，从 1 开始')
    jump.add_argument('--next', action='store_true', help='下一张符合条件的照片')
    jump.add_argument('--prev', action='store_true', help='上一张符合条件的照片')
    jump.add_argument('--reviews', action='store_true', help='当前目标全部待复核照片，每页 20 条')
    jump.add_argument('--review', metavar='N|next|prev|NAME', help='定位待复核照片，可用序号、方向或文件名')
    parser.add_argument('--matches', action='store_true', help='返回匹配文件名，每页最多 100 张')
    parser.add_argument('--offset', type=int, default=0, help='跳过指定数量的匹配照片')
    jump.add_argument('--export', choices=['current','all'], help='预览当前目标或全部目标的 JPG 导出')
    jump.add_argument('--confirm-export', metavar='ID', help='确认最近一次预览并写入 JPG')
    jump.add_argument('--cancel-export', metavar='ID', help='取消导出预览')
    parser.add_argument('--dest', type=Path, help='预览时指定导出父目录')
    parser.add_argument('--naming', choices=['species','original','target','sequence'], help='文件命名方式')
    parser.add_argument('--prefix', help='文件名前缀')
    args = parser.parse_args()
    if not args.export and any(v is not None for v in (args.dest,args.naming,args.prefix)):
        parser.error('更改目录或命名请用 --export 重新预览')
    if args.export or args.confirm_export is not None or args.cancel_export is not None:
        if args.clear or args.date or args.stars or args.matches or args.offset:
            parser.error('导出范围独立于浏览筛选，请单独使用导出命令')
    control = any((args.export,args.confirm_export is not None,args.cancel_export is not None,args.date is not None, args.stars is not None, args.clear, args.photo is not None,
                   args.nth is not None, args.next, args.prev, args.matches, args.reviews, args.review is not None))
    if control:
        if args.folder or args.no_browser or args.list or args.status is not None or args.bind or args.unbind:
            parser.error('请单独使用浏览指令，指定窗口用 --window ID')
        print(json.dumps(live_status.navigate(args, parser), ensure_ascii=False, indent=2))
        return
    if args.window or args.offset:
        parser.error('请同时指定浏览操作')
    if args.list or args.status is not None or args.bind or args.unbind:
        if args.folder or args.no_browser:
            parser.error('查询时无需指定照片目录或 --no-browser')
        print(json.dumps(live_status.query(args, parser), ensure_ascii=False, indent=2))
        return
    folder = args.folder
    if folder is None:
        os.environ.pop('FLOCK_RAW_DIR', None)
    else:
        folder = folder.expanduser().resolve()
        if not folder.is_dir():
            parser.error(f'找不到文件夹：{folder}')
        os.environ['FLOCK_RAW_DIR'] = str(folder)
    from socketserver import TCPServer
    from werkzeug.serving import ThreadedWSGIServer

    class LocalServer(ThreadedWSGIServer):
        def server_bind(self):
            # HTTPServer normally performs a potentially slow reverse DNS lookup.
            TCPServer.server_bind(self)
            self.server_name, self.server_port = self.server_address

    try:
        from app import app
    except OSError as exc:
        parser.error(str(exc))
    with LocalServer('127.0.0.1', 0, app) as server:
        url = f'http://127.0.0.1:{server.server_port}/'
        print(f"FlockTrack  {url}  {folder or '未选择文件夹'}", flush=True)
        live_status.register(url, folder)
        try:
            if desktop and not args.no_browser:
                return desktop(server, url)
            if not args.no_browser:
                webbrowser.open(url)
            server.serve_forever()
        finally:
            live_status.unregister()


if __name__ == '__main__':
    main()
