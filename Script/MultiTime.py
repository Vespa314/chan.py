"""同一标的的日线、30 分钟、5 分钟缠论图，画在同一个 PyQtGraph 窗口。

日线区间与 main_qa_clickhouse.py 相同。30 分钟默认从最近一根已确认日线段的起点日画到日线最后一根 K 线那天。
5 分钟从最近一根已确认 30 分钟线段的起点 K 线画起，时间精确到这根 30 分钟 K 线。
传 --seg-from end 改为从对应线段的终点开始。三幅图都不画买卖点。

用法::

    .venv/bin/python Script/MultiTime.py
    .venv/bin/python Script/MultiTime.py --code 000852.SH --begin 2024-01-01 --end 2024-09-01
    .venv/bin/python Script/MultiTime.py --code 000852.SH --seg-from end
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

# Qt 的 xcb 插件依赖这几份库。动态链接器只认进程启动时的 LD_LIBRARY_PATH。
_QT_LIB = _ROOT / ".venv" / "lib" / "qt-xcb"
if _QT_LIB.is_dir() and str(_QT_LIB) not in os.environ.get("LD_LIBRARY_PATH", "").split(":"):
    os.environ["LD_LIBRARY_PATH"] = (
        f"{_QT_LIB}:{os.environ['LD_LIBRARY_PATH']}"
        if os.environ.get("LD_LIBRARY_PATH")
        else str(_QT_LIB)
    )
    os.environ.setdefault("QT_QPA_PLATFORM", "xcb")
    os.execv(sys.executable, [sys.executable, *sys.argv])

import argparse

from PyQt5 import QtWidgets

from Chan import CChan
from ChanConfig import CChanConfig
from Common.CEnum import AUTYPE, DATA_SRC, KL_TYPE
from Plot.QtPlotDriver import CQtPlotDriver

_LEVELS = (
    ("日线", KL_TYPE.K_DAY),
    ("30分钟", KL_TYPE.K_30M),
    ("5分钟", KL_TYPE.K_5M),
)


def chan_config() -> CChanConfig:
    return CChanConfig({
        "bi_strict": True,
        "trigger_step": False,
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


def plot_config() -> dict:
    return {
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
        "plot_segbsp": True,
        "plot_demark": False,
        "plot_marker": False,
        "plot_rsi": False,
        "plot_kdj": False,
    }


def load_chan(code: str, level: KL_TYPE, begin: str, end: str | None) -> CChan:
    return CChan(
        code=code,
        begin_time=begin,
        end_time=end,
        data_src=DATA_SRC.DuckDBParquet,
        lv_list=[level],
        config=chan_config(),
        autype=AUTYPE.QFQ,
    )


def last_bar_date(chan: CChan) -> str:
    last = None
    for klc in chan[0].lst:
        if klc.lst:
            last = klc.lst[-1]
    if last is None:
        raise SystemExit(f"{chan.code} 没有 K 线")
    return last.time.toDateStr("-")


def last_sure_klu(chan: CChan, seg_from: str):
    for seg in reversed(list(chan[0].seg_list)):
        if seg.is_sure:
            return seg.get_begin_klu() if seg_from == "begin" else seg.get_end_klu()
    return None


def last_sure_date(chan: CChan, seg_from: str) -> str | None:
    klu = last_sure_klu(chan, seg_from)
    if klu is None:
        return None
    return klu.time.toDateStr("-")


def last_sure_clock(chan: CChan, seg_from: str) -> str | None:
    klu = last_sure_klu(chan, seg_from)
    if klu is None:
        return None
    t = klu.time
    return f"{t.year:04}-{t.month:02}-{t.day:02} {t.hour:02}:{t.minute:02}:{t.second:02}"


def main() -> None:
    parser = argparse.ArgumentParser(description="日线 / 30分钟 / 5分钟同屏缠论图")
    parser.add_argument("--code", default="000001.XSHG", help="数据湖代码，例如 000001.XSHG / 000852.SH")
    parser.add_argument("--begin", default="2024-01-01", help="日线起始日期 YYYY-MM-DD")
    parser.add_argument("--end", default=None, help="日线结束日期，默认至今")
    parser.add_argument(
        "--seg-from",
        choices=("begin", "end"),
        default="begin",
        help="30分钟按日期、5分钟按该K线时间，从上一周期最近已确认线段的起点(begin)或终点(end)开始，默认 begin",
    )
    parser.add_argument("--out", default="./output/multitime", help="--no-show 时的图片目录或文件名前缀")
    parser.add_argument("--no-show", action="store_true", help="只导出三张图片，不弹出窗口")
    args = parser.parse_args()

    print(f"日线 {args.code} {args.begin} -> {args.end or '至今'}", flush=True)
    daily = load_chan(args.code, KL_TYPE.K_DAY, args.begin, args.end)
    end_date = last_bar_date(daily)

    point = "起点" if args.seg_from == "begin" else "终点"
    begin_30 = last_sure_date(daily, args.seg_from)
    if begin_30 is None:
        begin_30 = args.begin
        print(f"日线没有已确认线段，30分钟起点退回 {begin_30}", flush=True)
    else:
        print(f"30分钟起点 = 最近已确认日线段{point} {begin_30}", flush=True)
    print(f"30分钟 {begin_30} -> {end_date}", flush=True)
    m30 = load_chan(args.code, KL_TYPE.K_30M, begin_30, end_date)

    begin_5 = last_sure_clock(m30, args.seg_from)
    if begin_5 is None:
        begin_5 = begin_30
        print(f"30分钟没有已确认线段，5分钟起点退回 {begin_5}", flush=True)
    else:
        print(f"5分钟起点 = 最近已确认30分钟线段{point}K线 {begin_5}", flush=True)
    print(f"5分钟 {begin_5} -> {end_date}", flush=True)
    m5 = load_chan(args.code, KL_TYPE.K_5M, begin_5, end_date)

    ranges = (
        ("日线", daily, args.begin, end_date),
        ("30分钟", m30, begin_30, end_date),
        ("5分钟", m5, begin_5, end_date),
    )
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv)
    drivers = [
        CQtPlotDriver(
            chan,
            plot_config=plot_config(),
            plot_para={"figure": {"w": 24, "h": 8}},
            create_app=False,
        )
        for _, chan, _, _ in ranges
    ]
    for (title, _, begin, end), driver in zip(ranges, drivers):
        driver.widget.setWindowTitle(f"{args.code} {title} {begin} -> {end}")

    if args.no_show:
        out = Path(args.out)
        if out.suffix:
            out.parent.mkdir(parents=True, exist_ok=True)
            stems = [out.with_name(f"{out.stem}_{name}{out.suffix}") for name, _, _, _ in ranges]
        else:
            out.mkdir(parents=True, exist_ok=True)
            stems = [out / f"{name}.png" for name, _, _, _ in ranges]
        for path, driver in zip(stems, drivers):
            driver.save2img(str(path))
            print(f"saved: {path}", flush=True)
        return

    window = QtWidgets.QMainWindow()
    window.setWindowTitle(
        f"{args.code}  日线 {args.begin}->{end_date}  |  30分钟 {begin_30}->{end_date}  |  5分钟 {begin_5}->{end_date}"
    )
    window.resize(1600, 1000)
    central = QtWidgets.QWidget()
    outer = QtWidgets.QVBoxLayout(central)
    outer.setContentsMargins(4, 4, 4, 4)
    reset_btn = QtWidgets.QPushButton("复原")
    reset_btn.clicked.connect(lambda: [driver.reset_view() for driver in drivers])
    row = QtWidgets.QHBoxLayout()
    row.addWidget(reset_btn)
    row.addStretch(1)
    outer.addLayout(row)
    scroll = QtWidgets.QScrollArea()
    scroll.setWidgetResizable(True)
    inner = QtWidgets.QWidget()
    layout = QtWidgets.QVBoxLayout(inner)
    for driver in drivers:
        driver.widget.setMinimumHeight(520)
        layout.addWidget(driver.widget)
    scroll.setWidget(inner)
    outer.addWidget(scroll, stretch=1)
    window.setCentralWidget(central)
    window.show()
    app.exec_()


if __name__ == "__main__":
    main()
