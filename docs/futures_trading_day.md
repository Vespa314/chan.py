# 期货夜盘与交易日

期货夜盘的实际时间和所属交易日不在同一天，例如周五 21:00 的夜盘属于下周一。
`CTime` 可以携带一个可选的 `trading_day`，与实际时间分开保存：

- `year/month/day/hour/minute/second`、`ts` 和时间比较仍使用实际时间，排序不受影响。
- 子 K 线带有 `trading_day` 时，它按交易日归属到日线、周线及以上的父级别。
- 日内级别之间（如 60 分钟线与秒线）仍按实际结束时间对齐。
- 日线及以下父子级别的日期一致性检查使用交易日；未设置时交易日就是自然日期。

**不设置 `trading_day` 的数据，行为与之前完全相同。**

## 在自定义数据源中设置交易日

交易日应来自行情供应商或交易所：

```python
from Common.CTime import CTime

t = CTime.from_str('2026-07-03 21:00:01', trading_day='2026-07-06')
# 或 CTime(2026, 7, 3, 21, 0, 1, auto=False, trading_day='20260706')
```

`trading_day` 接受 `datetime.date`、`datetime.datetime`、`YYYY-MM-DD` 或 `YYYYMMDD`。
日线记录本身用所属交易日作日期；同一品种的所有日内级别都应携带交易日，
否则日内父子级别的一致性检查会报错。

## 没有交易日字段时

本项目不内置交易所日历。可以用真实的交易时段表自己映射，例如：

```python
from bisect import bisect_right
from datetime import datetime

# (开始, 结束, 交易日)，两端包含；请替换为交易所/供应商提供的实际时段，包括节假日和取消夜盘的情况
SESSIONS = [
    (datetime(2026, 7, 3, 21), datetime(2026, 7, 4, 2, 30), '2026-07-06'),
    (datetime(2026, 7, 6, 9), datetime(2026, 7, 6, 15), '2026-07-06'),
]
STARTS = [start for start, _, _ in SESSIONS]

def trading_day_of(ts: datetime):
    idx = bisect_right(STARTS, ts) - 1
    if idx >= 0 and ts <= SESSIONS[idx][1]:
        return SESSIONS[idx][2]
    raise ValueError(f'no trading session for {ts}')
```

交易时段规则可参考 [上期所交易规则](https://www.shfe.cn/regulation/exchangerules/rules/202606/t20260603_831934.html)。

## CSV 接入

在原有列的最后加一列 `trading_day`，加载器会从表头识别；没有表头时，
在 `CSV_API` 子类里把 `'trading_day'` 追加到 `self.columns` 末尾。

```csv
time,open,high,low,close,trading_day
2026-07-03 21:00:01,10,12,9,11,2026-07-06
2026-07-04 00:00:00,11,13,10,12,2026-07-06
2026-07-06 09:00:01,12,14,11,13,2026-07-06
```

带 `trading_day` 列的 CSV，起止时间的含义如下：

- 纯日期（如 `begin_time=end_time='2026-07-06'`）按交易日筛选，包含属于该交易日的前一晚夜盘。
- 带时间的边界按实际时间筛选，两端包含。
- 起止时间必须是 `CTime.from_str` 支持的格式，否则报 `PARA_ERROR`。

某行 `trading_day` 为空时回退到自然日期。不带 `trading_day` 列的 CSV 仍按原来的字符串比较筛选。

## 时区

时间戳沿用本机时区，请传入交易所本地时间，并让运行环境时区与行情一致。
