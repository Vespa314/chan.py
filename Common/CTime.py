from datetime import datetime


class CTime:
    def __init__(self, year, month, day, hour, minute, second=0, auto=True):
        self.year = year
        self.month = month
        self.day = day
        self.hour = hour
        self.minute = minute
        self.second = second
        self.auto = auto  # 自适应对天的理解
        self.set_timestamp()  # set self.ts

    def __str__(self):
        return self.to_str()

    def to_str(self, show_seconds=False):
        # 午夜整点沿用原有的纯日期显示；只有非零秒才追加秒，整分钟格式不变
        if self.hour == 0 and self.minute == 0 and self.second == 0 and not show_seconds:
            return f"{self.year:04}/{self.month:02}/{self.day:02}"
        text = f"{self.year:04}/{self.month:02}/{self.day:02} {self.hour:02}:{self.minute:02}"
        if self.second or show_seconds:
            text += f":{self.second:02}"
        return text

    @classmethod
    def from_str(cls, value, auto=None):
        """
        支持 YYYY-MM-DD、YYYYMMDD、YYYY-MM-DD HH:MM、YYYY-MM-DD HH:MM:SS、
        YYYYMMDDHHMMSS 和 YYYYMMDDHHMMSSmmm(毫秒被截断)。
        auto 为 None 时：纯日期取 True，带时间取 False。
        """
        n = len(value)
        if n in (8, 14, 17) and value.isdigit():
            parts = (value[0:4], value[4:6], value[6:8], value[8:10], value[10:12], value[12:14])
        elif n in (10, 16, 19) and value[4] == '-' and value[7] == '-' and \
                (n == 10 or (value[10] == ' ' and value[13] == ':' and (n == 16 or value[16] == ':'))):
            parts = (value[0:4], value[5:7], value[8:10], value[11:13], value[14:16], value[17:19])
        else:
            raise ValueError(f"unknown time format: {value!r}")
        if not all(p.isascii() and p.isdigit() for p in parts if p):
            raise ValueError(f"unknown time format: {value!r}")
        year, month, day, hour, minute, second = (int(p) if p else 0 for p in parts)
        if auto is None:
            auto = n in (8, 10)
        # 越界的日期或时间由 set_timestamp 里的 datetime 抛出 ValueError
        return cls(year, month, day, hour, minute, second, auto=auto)

    def toDateStr(self, splt=''):
        return f"{self.year:04}{splt}{self.month:02}{splt}{self.day:02}"

    def toDate(self):
        return CTime(self.year, self.month, self.day, 0, 0, auto=False)

    def set_timestamp(self):
        if self.hour == 0 and self.minute == 0 and self.second == 0 and self.auto:
            # 日线取当天最后一秒，当天所有分钟/秒级 K 线都不会晚于它
            date = datetime(self.year, self.month, self.day, 23, 59, 59)
        else:
            date = datetime(self.year, self.month, self.day, self.hour, self.minute, self.second)
        self.ts = date.timestamp()

    def __gt__(self, t2):
        return self.ts > t2.ts

    def __ge__(self, t2):
        return self.ts >= t2.ts
