import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from types import ModuleType
from unittest.mock import patch

import DataAPI
from Chan import CChan
from ChanConfig import CChanConfig
from Common.CEnum import DATA_FIELD, DATA_SRC, KL_TYPE
from Common.ChanException import CChanException, ErrCode
from Common.CTime import CTime
from DataAPI import csvAPI
from KLine.KLine_Unit import CKLine_Unit


def bar(timestamp):
    return CKLine_Unit({
        DATA_FIELD.FIELD_TIME: CTime.from_str(timestamp),
        DATA_FIELD.FIELD_OPEN: 10,
        DATA_FIELD.FIELD_HIGH: 12,
        DATA_FIELD.FIELD_LOW: 9,
        DATA_FIELD.FIELD_CLOSE: 11,
    })


class ParseTests(unittest.TestCase):
    def test_formats_preserve_seconds_and_order(self):
        for text in ('2026-07-03 09:30:01', '20260703093001', '20260703093001123'):
            with self.subTest(text=text):
                time = CTime.from_str(text)
                self.assertEqual(time.second, 1)
                self.assertFalse(time.auto)
                self.assertEqual(str(time), '2026/07/03 09:30:01')
                self.assertGreater(CTime.from_str('2026-07-03 09:30:02'), time)

    def test_display_stays_compatible(self):
        self.assertEqual(str(CTime.from_str('2026-07-03 09:30')), '2026/07/03 09:30')
        self.assertEqual(CTime.from_str('2026-07-03 09:30').to_str(show_seconds=True), '2026/07/03 09:30:00')
        # 午夜整点无论 auto 取值都保持原来的纯日期显示，避免已有 marker key 失配
        self.assertEqual(str(CTime(2026, 7, 4, 0, 0, auto=False)), '2026/07/04')
        self.assertEqual(str(CTime(2026, 7, 4, 0, 0).toDate()), '2026/07/04')
        self.assertEqual(str(CTime.from_str('2026-07-04 00:00:01')), '2026/07/04 00:00:01')

    def test_midnight_and_daily_timestamps(self):
        midnight = CTime.from_str('2026-07-04 00:00:00')
        self.assertEqual(datetime.fromtimestamp(midnight.ts), datetime(2026, 7, 4))
        # 带秒的午夜不再被平移到 23:59
        self.assertEqual(datetime.fromtimestamp(CTime(2026, 7, 4, 0, 0, 5).ts), datetime(2026, 7, 4, 0, 0, 5))
        for text in ('2026-07-03', '20260703'):
            with self.subTest(text=text):
                daily = CTime.from_str(text)
                self.assertTrue(daily.auto)
                self.assertEqual(str(daily), '2026/07/03')
                self.assertEqual(datetime.fromtimestamp(daily.ts), datetime(2026, 7, 3, 23, 59, 59))

    def test_invalid_input_is_rejected(self):
        for value in ('2026-07-03 09:30:60', '2026-02-30', '2026070309300', '2026/07/03',
                      '2026-07-03T09:30:00', '+026-07-03', 'garbage', ''):
            with self.subTest(value=value), self.assertRaises(ValueError):
                CTime.from_str(value)

    def test_all_adapters_keep_seconds(self):
        # 不需要安装 baostock/ccxt，也不联网
        def forget_adapters():
            for name in ('BaoStockAPI', 'ccxt'):
                DataAPI.__dict__.pop(name, None)
        self.addCleanup(forget_adapters)
        fakes = {'baostock': ModuleType('baostock'), 'ccxt': ModuleType('ccxt')}
        with patch.dict(sys.modules, fakes):
            from DataAPI.BaoStockAPI import parse_time_column as parse_bao
            from DataAPI.ccxt import CCXT
            exchange = CCXT('example', KL_TYPE.K_1S)
            for parser in (csvAPI.parse_time_column, parse_bao, exchange.parse_time_column):
                for value in ('2026-07-04 00:00:01', '20260704000001000'):
                    with self.subTest(parser=parser, value=value):
                        time = parser(value)
                        self.assertEqual(time.second, 1)
                        self.assertEqual(datetime.fromtimestamp(time.ts), datetime(2026, 7, 4, 0, 0, 1))


class LoadingTests(unittest.TestCase):
    def make_chan(self, levels):
        return CChan('example', lv_list=levels, config=CChanConfig({
            'trigger_step': True, 'print_warning': False,
            'max_kl_inconsistent_cnt': 1,
        }))

    def test_second_bars_are_distinct_and_monotonic(self):
        chan = self.make_chan([KL_TYPE.K_1S])
        chan.trigger_load({KL_TYPE.K_1S: [bar(f'2026-07-03 09:30:0{i}') for i in range(3)]})
        times = [klu.time.to_str() for klu in chan[0].klu_iter()]
        self.assertEqual(len(set(times)), 3)
        with self.assertRaises(CChanException) as error:
            chan.trigger_load({KL_TYPE.K_1S: [bar('2026-07-03 09:30:02')]})
        self.assertEqual(error.exception.errcode, ErrCode.KL_NOT_MONOTONOUS)

    def test_last_seconds_of_day_stay_under_daily_parent(self):
        chan = self.make_chan([KL_TYPE.K_DAY, KL_TYPE.K_1S])
        daily = [bar('2026-07-03'), bar('2026-07-04')]
        children = [bar('2026-07-03 23:59:30'), bar('2026-07-03 23:59:59'), bar('2026-07-04 00:00:01')]
        chan.trigger_load({KL_TYPE.K_DAY: daily, KL_TYPE.K_1S: children})
        self.assertIs(children[0].sup_kl, daily[0])
        self.assertIs(children[1].sup_kl, daily[0])
        self.assertIs(children[2].sup_kl, daily[1])
        self.assertFalse(chan.kl_inconsistent_detail)

    def test_csv_seconds_and_legacy_filters(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / 'DataAPI').mkdir()
            (root / 'example_1s.csv').write_text(
                'time,open,high,low,close\n'
                '2026-07-03 09:30:00,10,12,9,11\n'
                '2026-07-03 09:30:01,10,12,9,11\n'
                '2026-07-03 09:30:02,10,12,9,11\n'
                '2026-07-04 00:00:00,10,12,9,11\n', encoding='utf-8')
            with patch.object(csvAPI, '__file__', str(root / 'DataAPI' / 'csvAPI.py')):
                api = csvAPI.CSV_API('example', KL_TYPE.K_1S, '2026-07-03 09:30:01', '2026-07-04')
                times = [klu.time for klu in api.get_kl_data()]
                # 起止过滤仍是原来的字符串比较
                self.assertEqual([t.second for t in times], [1, 2])
                chan = CChan('example', data_src=DATA_SRC.CSV, lv_list=[KL_TYPE.K_1S],
                             config=CChanConfig({'print_warning': False}))
                loaded = [klu.time for klu in chan[0].klu_iter()]
                self.assertEqual(len(loaded), 4)
                self.assertFalse(loaded[-1].auto)
                self.assertEqual(datetime.fromtimestamp(loaded[-1].ts), datetime(2026, 7, 4))


if __name__ == '__main__':
    unittest.main()
