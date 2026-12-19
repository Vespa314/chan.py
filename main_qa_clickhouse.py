"""从数据湖读取日线和 30 分钟，按父子 K 线联立画在同一个 Qt 窗口。

30 分钟从最后一根日线段的起点所对应的子 K 线画到结束。默认静态图，加 --animate 逐根播放。

用法::

    .venv/bin/python main_qa_clickhouse.py
    .venv/bin/python main_qa_clickhouse.py --code 000001.XSHG --begin 2024-09-24
    .venv/bin/python main_qa_clickhouse.py --animate
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

# Qt 的 xcb 插件依赖这几份库。动态链接器只认进程启动时的 LD_LIBRARY_PATH，
# 所以在导入 PyQt 之前带上虚拟环境里的库并重新启动自己。
_QT_LIB = Path(__file__).resolve().parent / ".venv" / "lib" / "qt-xcb"
if _QT_LIB.is_dir() and str(_QT_LIB) not in os.environ.get("LD_LIBRARY_PATH", "").split(":"):
    os.environ["LD_LIBRARY_PATH"] = (
        f"{_QT_LIB}:{os.environ['LD_LIBRARY_PATH']}"
        if os.environ.get("LD_LIBRARY_PATH")
        else str(_QT_LIB)
    )
    os.environ.setdefault("QT_QPA_PLATFORM", "xcb")
    os.execv(sys.executable, [sys.executable, *sys.argv])

import argparse

from Chan import CChan
from ChanConfig import CChanConfig
from Common.CEnum import AUTYPE, DATA_SRC, KL_TYPE
from Plot.QtAnimatePlotDriver import CQtAnimateDriver
from Plot.QtPlotDriver import CQtPlotDriver


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--code",
        default="000001.XSHG",
        help=(
            "数据湖代码："
            "个股 000001.XSHE / 000001.SZ；"
            "指数 000001.XSHG / 000001.SH / 399001.XSHE"
        ),
    )

    parser.add_argument("--begin", default="2024-01-01", help="起始日期 YYYY-MM-DD")
    parser.add_argument("--end", default=None, help="结束日期，默认至今")
    parser.add_argument("--out", default="./test_qa_clickhouse_qt.png", help="静态图导出路径")
    parser.add_argument("--animate", action="store_true", help="逐根动画；默认画静态图")
    parser.add_argument("--no-show", action="store_true", help="静态图只导出图片，不弹出窗口")
    args = parser.parse_args()

    lv_list = [KL_TYPE.K_DAY, KL_TYPE.K_30M, KL_TYPE.K_5M]

    config = CChanConfig({
        "bi_strict": True,
        "trigger_step": args.animate,
        "skip_step": 0,
        "divergence_rate": float("inf"),
        "bsp2_follow_1": False,
        "bsp3_follow_1": False,
        "min_zs_cnt": 0,
        "bs1_peak": False,
        "macd_algo": "peak",
        "bs_type": "1,2,3a,1p,2s,3b",
        "print_warning": True,
        "zs_algo": "normal",
    })

    plot_config = {
        "plot_kline": True,
        "plot_kline_combine": True,
        "plot_bi": True,
        "plot_seg": True,
        "plot_eigen": False,
        "plot_zs": False,
        "plot_segzs": True,
        "plot_macd": False,
        "plot_mean": False,
        "plot_channel": False,
        "plot_bsp": False,
        "plot_demark": False,
        "plot_marker": False,
        "plot_rsi": False,
        "plot_kdj": False,
    }

    plot_para = {
        "seg": {
            # 次级别从本级别最后一根线段的起点子 K 线画起，日线上标出这段范围。
            "sub_lv_cnt": 1,
        },
        "bi": {},
        "figure": {
            "animate_interval_ms": 50,
        },
        "marker": {},
    }

    chan = CChan(
        code=args.code,
        begin_time=args.begin,
        end_time=args.end,
        data_src=DATA_SRC.DuckDBParquet,
        lv_list=lv_list,
        config=config,
        autype=AUTYPE.QFQ,
    )

    if config.trigger_step:
        print(f"animate: code={args.code} levels=day,30min begin={args.begin}")
        CQtAnimateDriver(
            chan,
            plot_config=plot_config,
            plot_para=plot_para,
        )
        return

    driver = CQtPlotDriver(
        chan,
        plot_config=plot_config,
        plot_para=plot_para,
    )
    out_path = args.out if os.path.isabs(args.out) else os.path.abspath(args.out)
    driver.save2img(out_path)
    print(f"saved: {out_path}")
    for lv in chan.lv_list:
        klu_n = sum(len(klc.lst) for klc in chan[lv].lst)
        print(f"{lv.name}: klu={klu_n}, bi={len(chan[lv].bi_list)}, seg={len(chan[lv].seg_list)}")
    if not args.no_show:
        driver.show()


if __name__ == "__main__":
    main()
