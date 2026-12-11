"""电脑端纸面坐标工具入口；默认 GUI，--replay 离线重放已保存会话。"""
import argparse
from pathlib import Path
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument('--image', type=Path, help='打开指定图片；默认使用 ../pic/ 的实拍图')
    group.add_argument('--replay', type=Path, help='重放 session.json，不打开窗口')
    group.add_argument('--batch', type=Path, help='按批次 JSON 逐张手选四角')
    parser.add_argument('--output', type=Path, help='保存/重放结果根目录；每次新建子目录，不覆盖已有结果')
    args = parser.parse_args()
    try:
        if args.replay:
            from paper_mapping.session import replay
            print(replay(args.replay, args.output or Path(__file__).resolve().parent/'mapping-runs'))
        else:
            import tkinter as tk
            from paper_mapping.gui import PaperMappingApp
            if args.batch:
                from paper_mapping.review import load_manifest
                sources, automatic = load_manifest(args.batch)
            root = tk.Tk()
            if args.batch:
                PaperMappingApp(root, sources=sources, automatic=automatic,
                                output_root=args.output or args.batch.resolve().parent/'annotations')
            else:
                PaperMappingApp(root, args.image, output_root=args.output or Path(__file__).resolve().parent/'mapping-runs')
            root.mainloop()
        return 0
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(f'操作失败：{error}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
