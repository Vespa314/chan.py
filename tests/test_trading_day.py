import copy
import pickle
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest.mock import patch

from Chan import CChan
from ChanConfig import CChanConfig
from Common.CEnum import DATA_FIELD, DATA_SRC, KL_TYPE
from Common.ChanException import CChanException, ErrCode
from Common.CTime import CTime
from DataAPI import csvAPI
from KLine.KLine_Unit import CKLine_Unit


def bar(timestamp, trading_day=None):
    return CKLine_Unit({
        DATA_FIELD.FIELD_TIME: CTime.from_str(timestamp, trading_day=trading_day),
        DATA_FIELD.FIELD_OPEN: 10,
        DATA_FIELD.FIELD_HIGH: 12,
        DATA_FIELD.FIELD_LOW: 9,
        DATA_FIELD.FIELD_CLOSE: 11,
    })


class TradingDayTests(unittest.TestCase):
    def test_trading_day_does_not_change_chronology(self):
        night = CTime.from_str('2026-07-03 21:00:01', trading_day='20260706')
        self.assertTrue(night.has_trading_day)
        self.assertEqual(night.trading_day, date(2026, 7, 6))
        self.assertEqual(datetime.fromtimestamp(night.ts), datetime(2026, 7, 3, 21, 0, 1))
        self.assertEqual(str(night), '2026/07/03 21:00:01')
        for restored in (copy.deepcopy(night), pickle.loads(pickle.dumps(night))):
            self.assertEqual(restored.trading_day, night.trading_day)
            self.assertEqual(restored.ts, night.ts)
        del night._trading_day  # 模拟旧版本 pickle 出来的 CTime
        self.assertFalse(night.has_trading_day)
        self.assertEqual(night.trading_day, date(2026, 7, 3))

    def test_trading_day_inputs(self):
        for value in ('2026-07-06', '20260706', date(2026, 7, 6), datetime(2026, 7, 6, 9)):
            with self.subTest(value=value):
                self.assertEqual(CTime(2026, 7, 3, 21, 0, auto=False, trading_day=value).trading_day, date(2026, 7, 6))
        for value in ('not-a-date', '2026-02-30', '2026-07-06 09:00', 20260706):
            with self.subTest(value=value), self.assertRaises(ValueError):
                CTime.from_str('2026-07-03 21:00', trading_day=value)


class LoadingTests(unittest.TestCase):
    def make_chan(self, levels):
        return CChan('example', lv_list=levels, config=CChanConfig({
            'trigger_step': True, 'print_warning': False,
            'max_kl_inconsistent_cnt': 1,
        }))

    def test_weekend_night_routes_to_next_daily_parent(self):
        chan = self.make_chan([KL_TYPE.K_DAY, KL_TYPE.K_1S])
        children = [
            bar('2026-07-03 15:00:00'),
            bar('2026-07-03 21:00:01', '2026-07-06'),
            bar('2026-07-04 00:00:00', '2026-07-06'),
            bar('2026-07-06 15:00:00'),
            bar('2026-07-06 21:00:01', '2026-07-07'),
        ]
        chan.trigger_load({KL_TYPE.K_DAY: [bar('2026-07-03')], KL_TYPE.K_1S: children})
        self.assertEqual(children[0].sup_kl.time.trading_day, date(2026, 7, 3))
        self.assertIsNone(children[1].sup_kl)  # 周五夜盘留在缓存，等待周一日线
        chan.trigger_load({KL_TYPE.K_DAY: [bar('2026-07-06'), bar('2026-07-07')]})
        self.assertEqual([child.sup_kl.time.trading_day for child in children], [
            date(2026, 7, 3), date(2026, 7, 6), date(2026, 7, 6), date(2026, 7, 6), date(2026, 7, 7),
        ])
        self.assertFalse(chan.kl_inconsistent_detail)

    def test_without_trading_day_alignment_is_unchanged(self):
        # 未设置交易日的夜盘仍按实际时间挂在当天日线下，与原行为一致
        chan = self.make_chan([KL_TYPE.K_DAY, KL_TYPE.K_1S])
        daily = [bar('2026-07-03'), bar('2026-07-06')]
        children = [bar('2026-07-03 21:00:01'), bar('2026-07-06 09:00:01')]
        chan.trigger_load({KL_TYPE.K_DAY: daily, KL_TYPE.K_1S: children})
        self.assertIs(children[0].sup_kl, daily[0])
        self.assertIs(children[1].sup_kl, daily[1])

    def test_intraday_parent_crosses_midnight_using_real_time(self):
        chan = self.make_chan([KL_TYPE.K_60M, KL_TYPE.K_1S])
        parents = [bar('2026-07-04 00:00:01', '2026-07-06'), bar('2026-07-04 01:00:01', '2026-07-06')]
        children = [bar('2026-07-03 23:59:59', '2026-07-06'), bar('2026-07-04 00:00:01', '2026-07-06'),
                    bar('2026-07-04 00:00:02', '2026-07-06')]
        chan.trigger_load({KL_TYPE.K_60M: parents, KL_TYPE.K_1S: children})
        self.assertIs(children[0].sup_kl, parents[0])
        self.assertIs(children[1].sup_kl, parents[0])
        self.assertIs(children[2].sup_kl, parents[1])

    def test_weekly_parent_does_not_consume_next_weeks_night(self):
        chan = self.make_chan([KL_TYPE.K_WEEK, KL_TYPE.K_1S])
        parents = [bar('2026-07-03'), bar('2026-07-10')]
        children = [bar('2026-07-03 15:00:00', '2026-07-03'), bar('2026-07-03 21:00:01', '2026-07-06')]
        chan.trigger_load({KL_TYPE.K_WEEK: parents, KL_TYPE.K_1S: children})
        self.assertIs(children[0].sup_kl, parents[0])
        self.assertIs(children[1].sup_kl, parents[1])

    def test_three_levels_keep_daily_and_intraday_boundaries(self):
        chan = self.make_chan([KL_TYPE.K_DAY, KL_TYPE.K_60M, KL_TYPE.K_1S])
        daily = bar('2026-07-06')
        parents = [bar('2026-07-03 22:00:00', '2026-07-06'), bar('2026-07-04 00:00:01', '2026-07-06')]
        children = [bar('2026-07-03 21:00:01', '2026-07-06'), bar('2026-07-04 00:00:00', '2026-07-06')]
        chan.trigger_load({KL_TYPE.K_DAY: [daily], KL_TYPE.K_60M: parents, KL_TYPE.K_1S: children})
        self.assertEqual(daily.sub_kl_list, parents)
        self.assertIs(children[0].sup_kl, parents[0])
        self.assertIs(children[1].sup_kl, parents[1])

    def test_mismatched_trading_day_still_rejected(self):
        chan = self.make_chan([KL_TYPE.K_60M, KL_TYPE.K_1S])
        with self.assertRaises(CChanException) as error:
            chan.trigger_load({
                KL_TYPE.K_60M: [bar('2026-07-04 00:00:01', '2026-07-06')],
                KL_TYPE.K_1S: [bar('2026-07-03 23:59:59')],
            })
        self.assertEqual(error.exception.errcode, ErrCode.KL_TIME_INCONSISTENT)


class CsvTests(unittest.TestCase):
    def write(self, root, name, text):
        (root / name).write_text(text, encoding='utf-8')

    def test_csv_trading_day_column_and_filters(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / 'DataAPI').mkdir()
            self.write(root, 'example_day.csv', 'time,open,high,low,close\n2026-07-06,10,12,9,11\n')
            self.write(root, 'example_1s.csv',
                       'time,open,high,low,close,trading_day\n'
                       '2026-07-03 21:00:01,10,12,9,11,20260706\n'
                       '2026-07-04 00:00:00,10,12,9,11,2026-07-06\n'
                       '2026-07-06 15:00:00,10,12,9,11,2026-07-06\n'
                       '2026-07-06 21:00:01,10,12,9,11,2026-07-07\n')
            with patch.object(csvAPI, '__file__', str(root / 'DataAPI' / 'csvAPI.py')):
                # 纯日期边界按交易日：包含 7-06 之前的夜盘，不包含 7-06 晚上属于 7-07 的夜盘
                chan = CChan('example', begin_time='2026-07-06', end_time='2026-07-06',
                             data_src=DATA_SRC.CSV, lv_list=[KL_TYPE.K_DAY, KL_TYPE.K_1S],
                             config=CChanConfig({'max_kl_inconsistent_cnt': 1, 'print_warning': False}))
                children = list(chan[0].klu_iter())[0].sub_kl_list
                self.assertEqual(len(children), 3)
                self.assertEqual((children[0].time.day, children[0].time.second), (3, 1))
                # 带时间的边界按实际时间，两端包含
                api = csvAPI.CSV_API('example', KL_TYPE.K_1S, '2026-07-04 00:00:00', '2026-07-06 15:00:00')
                self.assertEqual(len(list(api.get_kl_data())), 2)
                with self.assertRaises(CChanException) as error:
                    list(csvAPI.CSV_API('example', KL_TYPE.K_1S, '2026/07/06').get_kl_data())
                self.assertEqual(error.exception.errcode, ErrCode.PARA_ERROR)

    def test_empty_trading_day_falls_back_to_calendar_date(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / 'DataAPI').mkdir()
            self.write(root, 'example_1s.csv',
                       'time,open,high,low,close,trading_day\n'
                       '2026-07-03 09:00:01,10,12,9,11,\n')
            with patch.object(csvAPI, '__file__', str(root / 'DataAPI' / 'csvAPI.py')):
                [klu] = list(csvAPI.CSV_API('example', KL_TYPE.K_1S).get_kl_data())
                self.assertFalse(klu.time.has_trading_day)
                self.assertEqual(klu.time.trading_day, date(2026, 7, 3))


if __name__ == '__main__':
    unittest.main()
