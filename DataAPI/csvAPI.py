import os

from Common.CEnum import DATA_FIELD, KL_TYPE
from Common.ChanException import CChanException, ErrCode
from Common.CTime import CTime
from Common.func_util import kltype_lt_day, str2float
from KLine.KLine_Unit import CKLine_Unit

from .CommonStockAPI import CCommonStockApi


TRADING_DAY_COLUMN = 'trading_day'  # 可选列：行情源/交易所给出的交易日，如期货夜盘归属的下一交易日


def create_item_dict(data, column_name, auto=True):
    trading_day = None
    if TRADING_DAY_COLUMN in column_name:
        trading_day = data[column_name.index(TRADING_DAY_COLUMN)].strip() or None
    item = {}
    for name, value in zip(column_name, data):
        if name == TRADING_DAY_COLUMN:
            continue
        item[name] = parse_time_column(value, auto, trading_day) if name == DATA_FIELD.FIELD_TIME else str2float(value)
    return item


def parse_time_column(inp, auto=True, trading_day=None):
    # 20210902113000000 / 20210902113000 / 2021-09-13 / 2021-09-13 11:30 / 2021-09-13 11:30:01
    return CTime.from_str(inp, auto=auto, trading_day=trading_day)


def parse_bound(value):
    if value is None:
        return None
    try:
        return CTime.from_str(value)
    except ValueError:
        raise CChanException(f"带{TRADING_DAY_COLUMN}列的CSV无法解析起止时间: {value}", ErrCode.PARA_ERROR)


def out_of_range(time, begin, end):
    # 纯日期边界按交易日比较（包含该交易日之前的夜盘），带时间的边界按实际时间比较
    if begin is not None and (time.trading_day < begin.trading_day if begin.auto else time.ts < begin.ts):
        return True
    if end is not None and (time.trading_day > end.trading_day if end.auto else time.ts > end.ts):
        return True
    return False


class CSV_API(CCommonStockApi):
    def __init__(self, code, k_type=KL_TYPE.K_DAY, begin_date=None, end_date=None, autype=None):
        self.headers_exist = True  # 第一行是否是标题，如果是数据，设置为False
        self.columns = [
            DATA_FIELD.FIELD_TIME,
            DATA_FIELD.FIELD_OPEN,
            DATA_FIELD.FIELD_HIGH,
            DATA_FIELD.FIELD_LOW,
            DATA_FIELD.FIELD_CLOSE,
            # DATA_FIELD.FIELD_VOLUME,
            # DATA_FIELD.FIELD_TURNOVER,
            # DATA_FIELD.FIELD_TURNRATE,
        ]  # 每一列字段
        self.time_column_idx = self.columns.index(DATA_FIELD.FIELD_TIME)
        super(CSV_API, self).__init__(code, k_type, begin_date, end_date, autype)

    def get_kl_data(self):
        cur_path = os.path.dirname(os.path.realpath(__file__))
        k_type = self.k_type.name[2:].lower()
        file_path = f"{cur_path}/../{self.code}_{k_type}.csv"
        if not os.path.exists(file_path):
            raise CChanException(f"file not exist: {file_path}", ErrCode.SRC_DATA_NOT_FOUND)

        columns = list(self.columns)
        auto = not kltype_lt_day(self.k_type)
        bounds = None
        for line_number, line in enumerate(open(file_path, 'r')):
            data = line.strip("\n").split(",")
            if self.headers_exist and line_number == 0:
                # 表头最后一列为 trading_day 时自动启用交易日；无表头时可在 self.columns 末尾追加该列
                if data[-1].strip() == TRADING_DAY_COLUMN and TRADING_DAY_COLUMN not in columns:
                    columns.append(TRADING_DAY_COLUMN)
                continue
            if len(data) != len(columns):
                raise CChanException(f"file format error: {file_path}", ErrCode.SRC_DATA_FORMAT_ERROR)
            if TRADING_DAY_COLUMN not in columns:
                # 不带交易日的 CSV 保持原有的字符串比较
                if self.begin_date is not None and data[self.time_column_idx] < self.begin_date:
                    continue
                if self.end_date is not None and data[self.time_column_idx] > self.end_date:
                    continue
                yield CKLine_Unit(create_item_dict(data, columns, auto=auto))
                continue
            if bounds is None:
                bounds = (parse_bound(self.begin_date), parse_bound(self.end_date))
            item = create_item_dict(data, columns, auto=auto)
            if out_of_range(item[DATA_FIELD.FIELD_TIME], *bounds):
                continue
            yield CKLine_Unit(item)

    def SetBasciInfo(self):
        pass

    @classmethod
    def do_init(cls):
        pass

    @classmethod
    def do_close(cls):
        pass
