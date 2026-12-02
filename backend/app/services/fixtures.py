"""离线 Fixture 版 MapProvider。

没有可用的高德 Web 服务 Key 时（M1/M2 离线开发），用内置种子数据实现
``MapProvider``，保证四 Agent 链路在无网络环境下可复现运行。

**边界**：
- 数据覆盖成都 / 北京 / 西安 / 杭州（中国大陆），境外或未知城市抛出
  ``UnsupportedDestinationError``，由上层转成 400。
- ``static_map_bytes`` 属于 M3 的静态地图代理，这里直接抛 ``NotImplementedError``。
- 坐标系固定 GCJ-02，与高德保持一致，避免 M2 切换时前端坐标漂移。
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from app.tools.map_provider import (
    MapProvider,
    POIResult,
    RouteResult,
    UnsupportedDestinationError,
)


@dataclass(frozen=True)
class _Seed:
    """种子 POI：``price`` 对景点是门票（元/人），餐饮是人均，酒店是房费/晚。

    ``price=None`` 表示上游未返回门票价（对应 ``ticket_source="unknown"``），
    由预算评审 Agent 按类目基准价补全。
    """

    poi_id: str
    name: str
    type: str
    lng: float
    lat: float
    tags: tuple[str, ...]
    price: float | None
    rating: float
    open_time: str
    duration_min: int
    address: str


_CITY_CENTERS: dict[str, tuple[float, float, str]] = {
    "成都": (104.0657, 30.6595, "510100"),
    "北京": (116.4074, 39.9042, "110100"),
    "西安": (108.9398, 34.3416, "610100"),
    "杭州": (120.1551, 30.2741, "330100"),
}

_CITY_SEEDS: dict[str, list[_Seed]] = {
    "成都": [
        # --- 景点 ---
        _Seed("CD-A01", "成都大熊猫繁育研究基地", "attraction", 104.1470, 30.7356,
              ("自然风光", "亲子", "摄影"), 55, 4.8, "07:30-18:00", 180, "成华区熊猫大道1375号"),
        _Seed("CD-A02", "武侯祠", "attraction", 104.0435, 30.6460,
              ("人文历史", "摄影"), 50, 4.7, "08:00-18:00", 90, "武侯区武侯祠大街231号"),
        _Seed("CD-A03", "杜甫草堂", "attraction", 104.0276, 30.6603,
              ("人文历史", "自然风光"), 50, 4.7, "09:00-18:00", 100, "青羊区青华路37号"),
        _Seed("CD-A04", "宽窄巷子", "attraction", 104.0555, 30.6694,
              ("人文历史", "摄影", "美食"), 0, 4.6, "08:00-22:00", 120, "青羊区金河路口"),
        _Seed("CD-A05", "锦里古街", "attraction", 104.0470, 30.6476,
              ("人文历史", "美食", "夜生活"), 0, 4.5, "09:00-22:00", 100, "武侯区武侯祠大街231号"),
        _Seed("CD-A06", "人民公园", "attraction", 104.0578, 30.6588,
              ("人文历史", "亲子"), 0, 4.6, "06:30-22:00", 60, "青羊区少城路12号"),
        _Seed("CD-A07", "四川博物院", "attraction", 104.0285, 30.6605,
              ("博物馆", "人文历史"), 0, 4.7, "09:00-17:00", 150, "青羊区浣花南路251号"),
        _Seed("CD-A08", "青羊宫", "attraction", 104.0380, 30.6644,
              ("人文历史",), 10, 4.5, "08:00-18:00", 60, "青羊区一环路西二段9号"),
        _Seed("CD-A09", "文殊院", "attraction", 104.0702, 30.6740,
              ("人文历史", "美食"), 0, 4.6, "08:00-17:00", 80, "青羊区文殊院街66号"),
        _Seed("CD-A10", "春熙路", "attraction", 104.0810, 30.6570,
              ("购物", "夜生活", "摄影"), 0, 4.5, "全天", 90, "锦江区春熙路"),
        _Seed("CD-A11", "太古里", "attraction", 104.0830, 30.6533,
              ("购物", "摄影", "夜生活"), 0, 4.7, "10:00-22:00", 90, "锦江区中纱帽街8号"),
        _Seed("CD-A12", "东郊记忆", "attraction", 104.1330, 30.6680,
              ("摄影", "夜生活", "人文历史"), 0, 4.6, "10:00-22:00", 120, "成华区建设南支路4号"),
        _Seed("CD-A13", "九眼桥", "attraction", 104.0950, 30.6420,
              ("夜生活", "美食"), 0, 4.4, "18:00-02:00", 90, "锦江区九眼桥"),
        _Seed("CD-A14", "都江堰景区", "attraction", 103.6180, 31.0020,
              ("自然风光", "人文历史"), 80, 4.8, "08:00-18:00", 180, "都江堰市公园路"),
        # --- 餐饮（人均） ---
        _Seed("CD-F01", "陈麻婆豆腐（骡马市店）", "food", 104.0605, 30.6700,
              ("美食", "川菜", "辣"), 65, 4.6, "10:30-21:00", 60, "青羊区西玉龙街197号"),
        _Seed("CD-F02", "小龙坎火锅（春熙路店）", "food", 104.0790, 30.6620,
              ("美食", "火锅", "辣"), 110, 4.7, "11:00-02:00", 90, "锦江区春熙路南段"),
        _Seed("CD-F03", "蜀大侠火锅（总府路店）", "food", 104.0750, 30.6650,
              ("美食", "火锅", "辣"), 120, 4.7, "11:00-23:00", 90, "锦江区总府路"),
        _Seed("CD-F04", "龙抄手总店", "food", 104.0800, 30.6560,
              ("美食", "小吃"), 40, 4.4, "09:00-21:00", 45, "锦江区春熙路南段"),
        _Seed("CD-F05", "钟水饺（武侯祠店）", "food", 104.0570, 30.6600,
              ("美食", "小吃"), 35, 4.5, "09:00-21:00", 45, "青羊区同仁路"),
        _Seed("CD-F06", "甜水面（宽窄巷子店）", "food", 104.0680, 30.6720,
              ("美食", "小吃", "辣"), 25, 4.4, "10:00-21:00", 40, "青羊区宽窄巷子"),
        _Seed("CD-F07", "川北凉粉（锦里店）", "food", 104.0620, 30.6680,
              ("美食", "小吃", "辣"), 20, 4.3, "10:00-20:00", 40, "青羊区锦里中路"),
        _Seed("CD-F08", "玉林串串香", "food", 104.0650, 30.6320,
              ("美食", "火锅", "辣", "夜生活"), 75, 4.6, "16:00-02:00", 90, "武侯区玉林路"),
        _Seed("CD-F09", "老妈蹄花（人民公园店）", "food", 104.0530, 30.6640,
              ("美食", "川菜"), 55, 4.5, "10:00-22:00", 60, "青羊区人民公园附近"),
        _Seed("CD-F10", "宜宾燃面（文殊院店）", "food", 104.0700, 30.6600,
              ("美食", "小吃", "辣"), 25, 4.4, "07:00-20:00", 30, "青羊区文殊院街"),
        _Seed("CD-F11", "饕林餐厅（太古里店）", "food", 104.0660, 30.6580,
              ("美食", "川菜"), 85, 4.6, "11:00-21:30", 75, "锦江区东大街"),
        _Seed("CD-F12", "烤匠（春熙路店）", "food", 104.0800, 30.6540,
              ("美食", "烤鱼", "辣"), 90, 4.7, "11:00-23:00", 80, "锦江区春熙路"),
        # --- 住宿（房费/晚） ---
        _Seed("CD-H01", "成都青旅（春熙路店）", "hotel", 104.0620, 30.6600,
              ("hostel",), 120, 4.4, "全天", 0, "锦江区暑袜北一街"),
        _Seed("CD-H02", "全季酒店（春熙路店）", "hotel", 104.0780, 30.6580,
              ("3star",), 280, 4.5, "全天", 0, "锦江区春熙路"),
        _Seed("CD-H03", "亚朵酒店（宽窄巷子店）", "hotel", 104.0560, 30.6680,
              ("4star",), 450, 4.7, "全天", 0, "青羊区通惠门路"),
        _Seed("CD-H04", "成都锦江宾馆", "hotel", 104.0580, 30.6560,
              ("5star",), 780, 4.6, "全天", 0, "武侯区人民南路二段"),
        _Seed("CD-H05", "成都丽思卡尔顿酒店", "hotel", 104.0700, 30.6500,
              ("5star",), 900, 4.8, "全天", 0, "青羊区顺城大街"),
    ],
    "北京": [
        _Seed("BJ-A01", "故宫博物院", "attraction", 116.3972, 39.9163,
              ("人文历史", "博物馆", "摄影"), 60, 4.9, "08:30-17:00", 180, "东城区景山前街4号"),
        _Seed("BJ-A02", "天安门广场", "attraction", 116.3912, 39.9053,
              ("人文历史", "摄影"), 0, 4.8, "05:00-22:00", 60, "东城区东长安街"),
        _Seed("BJ-A03", "颐和园", "attraction", 116.2750, 39.9990,
              ("自然风光", "人文历史"), 30, 4.8, "06:30-18:00", 180, "海淀区新建宫门路19号"),
        _Seed("BJ-A04", "天坛公园", "attraction", 116.4100, 39.8820,
              ("人文历史", "自然风光"), 34, 4.8, "06:00-21:00", 120, "东城区天坛内东里7号"),
        _Seed("BJ-A05", "八达岭长城", "attraction", 116.0200, 40.3540,
              ("自然风光", "户外运动", "人文历史"), 40, 4.8, "06:30-19:00", 240, "延庆区八达岭镇"),
        _Seed("BJ-A06", "南锣鼓巷", "attraction", 116.4030, 39.9370,
              ("人文历史", "美食", "购物"), 0, 4.4, "10:00-22:00", 90, "东城区南锣鼓巷"),
        _Seed("BJ-A07", "王府井大街", "attraction", 116.4110, 39.9090,
              ("购物", "美食", "夜生活"), 0, 4.4, "10:00-22:00", 90, "东城区王府井大街"),
        _Seed("BJ-A08", "什刹海", "attraction", 116.3860, 39.9410,
              ("自然风光", "夜生活", "摄影"), 0, 4.6, "全天", 120, "西城区什刹海"),
        _Seed("BJ-A09", "国家博物馆", "attraction", 116.4010, 39.9050,
              ("博物馆", "人文历史"), 0, 4.9, "09:00-17:00", 180, "东城区东长安街16号"),
        _Seed("BJ-F01", "全聚德（前门店）", "food", 116.4030, 39.9120,
              ("美食", "烤鸭"), 180, 4.5, "11:00-21:00", 90, "东城区前门大街30号"),
        _Seed("BJ-F02", "东来顺（王府井店）", "food", 116.4060, 39.9130,
              ("美食", "火锅"), 130, 4.6, "11:00-22:00", 90, "东城区王府井大街"),
        _Seed("BJ-F03", "局气（什刹海店）", "food", 116.4100, 39.9300,
              ("美食", "北京菜"), 95, 4.6, "11:00-22:00", 80, "西城区地安门西大街"),
        _Seed("BJ-F04", "庆丰包子铺（前门店）", "food", 116.4050, 39.9100,
              ("美食", "小吃"), 30, 4.3, "06:30-20:00", 40, "东城区前门大街"),
        _Seed("BJ-H01", "北京青旅（前门店）", "hotel", 116.4000, 39.9050,
              ("hostel",), 150, 4.3, "全天", 0, "东城区西打磨厂街"),
        _Seed("BJ-H02", "如家酒店（王府井店）", "hotel", 116.4100, 39.9140,
              ("3star",), 320, 4.4, "全天", 0, "东城区王府井大街"),
        _Seed("BJ-H03", "北京饭店", "hotel", 116.4070, 39.9090,
              ("5star",), 880, 4.7, "全天", 0, "东城区东长安街33号"),
        _Seed("BJ-H04", "什刹海四合院酒店", "hotel", 116.3880, 39.9400,
              ("4star",), 520, 4.6, "全天", 0, "西城区鸦儿胡同"),
        _Seed("BJ-H05", "北京王府井亚朵酒店", "hotel", 116.4140, 39.9160,
              ("4star",), 480, 4.6, "全天", 0, "东城区王府井大街"),
        _Seed("BJ-F05", "四季民福烤鸭（故宫店）", "food", 116.4020, 39.9170,
              ("美食", "烤鸭"), 160, 4.6, "10:30-22:00", 90, "东城区南池子大街"),
        _Seed("BJ-F06", "姚记炒肝（鼓楼店）", "food", 116.3960, 39.9410,
              ("美食", "小吃"), 40, 4.3, "06:30-21:00", 40, "东城区鼓楼东大街"),
        _Seed("BJ-F07", "南门涮肉（前海店）", "food", 116.3880, 39.9370,
              ("美食", "火锅"), 140, 4.6, "11:00-22:00", 90, "西城区前海东沿"),
        _Seed("BJ-F08", "护国寺小吃（护国寺店）", "food", 116.3800, 39.9340,
              ("美食", "小吃"), 30, 4.4, "06:00-20:30", 40, "西城区护国寺大街"),
    ],
    "西安": [
        _Seed("XA-A01", "秦始皇兵马俑博物馆", "attraction", 109.2780, 34.3840,
              ("人文历史", "博物馆"), 120, 4.9, "08:30-17:00", 180, "临潼区秦陵北路"),
        _Seed("XA-A02", "大雁塔", "attraction", 108.9640, 34.2180,
              ("人文历史", "摄影"), 40, 4.7, "08:00-17:30", 90, "雁塔区雁塔路"),
        _Seed("XA-A03", "西安城墙", "attraction", 108.9430, 34.2610,
              ("人文历史", "户外运动", "摄影"), 54, 4.8, "08:00-22:00", 120, "碑林区南大街"),
        _Seed("XA-A04", "回民街", "attraction", 108.9400, 34.2650,
              ("美食", "人文历史", "夜生活"), 0, 4.3, "10:00-23:00", 90, "莲湖区北院门"),
        _Seed("XA-A05", "陕西历史博物馆", "attraction", 108.9530, 34.2220,
              ("博物馆", "人文历史"), 0, 4.9, "09:00-17:30", 150, "雁塔区小寨东路91号"),
        _Seed("XA-A06", "大唐不夜城", "attraction", 108.9680, 34.2100,
              ("夜生活", "摄影", "购物"), 0, 4.7, "全天", 120, "雁塔区慈恩路"),
        _Seed("XA-A07", "钟楼", "attraction", 108.9450, 34.2620,
              ("人文历史", "摄影"), 30, 4.7, "08:30-20:30", 60, "碑林区东大街"),
        _Seed("XA-A08", "华清宫", "attraction", 109.2140, 34.3630,
              ("人文历史", "自然风光"), 120, 4.7, "07:00-18:00", 150, "临潼区华清路"),
        _Seed("XA-F01", "老潼关肉夹馍（回民街店）", "food", 108.9420, 34.2660,
              ("美食", "小吃"), 20, 4.5, "08:00-21:00", 30, "莲湖区北院门"),
        _Seed("XA-F02", "老孙家羊肉泡馍", "food", 108.9410, 34.2670,
              ("美食", "小吃"), 45, 4.6, "09:00-21:00", 60, "莲湖区北院门"),
        _Seed("XA-F03", "魏家凉皮（钟楼店）", "food", 108.9460, 34.2600,
              ("美食", "小吃", "辣"), 25, 4.4, "09:00-21:00", 30, "碑林区东大街"),
        _Seed("XA-F04", "长安大牌档（大雁塔店）", "food", 108.9610, 34.2200,
              ("美食", "陕菜"), 80, 4.6, "11:00-21:30", 80, "雁塔区慈恩路"),
        _Seed("XA-H01", "西安青旅（钟楼店）", "hotel", 108.9440, 34.2630,
              ("hostel",), 110, 4.3, "全天", 0, "碑林区南大街"),
        _Seed("XA-H02", "全季酒店（大雁塔店）", "hotel", 108.9600, 34.2200,
              ("3star",), 260, 4.5, "全天", 0, "雁塔区雁塔路"),
        _Seed("XA-H03", "西安曲江威斯汀", "hotel", 108.9750, 34.2050,
              ("5star",), 760, 4.7, "全天", 0, "雁塔区曲江新区"),
        _Seed("XA-H04", "城墙根民宿", "hotel", 108.9420, 34.2580,
              ("4star",), 380, 4.6, "全天", 0, "碑林区书院门"),
        _Seed("XA-H05", "西安钟楼亚朵酒店", "hotel", 108.9470, 34.2590,
              ("4star",), 360, 4.6, "全天", 0, "碑林区东大街"),
        _Seed("XA-F05", "子午路张记肉夹馍（大雁塔店）", "food", 108.9590, 34.2190,
              ("美食", "小吃"), 25, 4.5, "07:30-21:00", 30, "雁塔区小寨东路"),
        _Seed("XA-F06", "西安饭庄（东大街店）", "food", 108.9470, 34.2610,
              ("美食", "陕菜"), 95, 4.5, "11:00-21:00", 80, "碑林区东大街"),
        _Seed("XA-F07", "回坊粉蒸肉（大皮院店）", "food", 108.9390, 34.2680,
              ("美食", "小吃"), 35, 4.4, "09:00-21:00", 40, "莲湖区大皮院"),
        _Seed("XA-F08", "小贾八宝粥（回坊店）", "food", 108.9400, 34.2650,
              ("美食", "小吃"), 20, 4.3, "06:00-20:00", 30, "莲湖区北院门"),
    ],
    "杭州": [
        # --- 景点 ---
        _Seed("HZ-A01", "西湖", "attraction", 120.1485, 30.2450,
              ("自然风光", "摄影", "人文历史"), 0, 4.8, "全天", 120, "西湖区龙井路1号"),
        _Seed("HZ-A02", "灵隐寺", "attraction", 120.1010, 30.2408,
              ("人文历史", "自然风光"), 45, 4.7, "07:00-18:00", 120, "西湖区法云弄1号"),
        _Seed("HZ-A03", "雷峰塔", "attraction", 120.1488, 30.2314,
              ("人文历史", "摄影"), None, 4.5, "08:00-20:00", 90, "西湖区南山路15号"),
        _Seed("HZ-A04", "西溪国家湿地公园", "attraction", 120.0700, 30.2680,
              ("自然风光", "亲子", "户外运动"), 80, 4.6, "08:00-17:30", 150, "西湖区天目山路518号"),
        _Seed("HZ-A05", "河坊街", "attraction", 120.1700, 30.2380,
              ("美食", "购物", "人文历史"), 0, 4.4, "全天", 90, "上城区河坊街"),
        _Seed("HZ-A06", "南宋御街", "attraction", 120.1705, 30.2440,
              ("人文历史", "购物"), 0, 4.4, "全天", 90, "上城区中山中路"),
        _Seed("HZ-A07", "浙江省博物馆（孤山馆区）", "attraction", 120.1430, 30.2530,
              ("博物馆", "人文历史"), 0, 4.6, "09:00-17:00", 120, "西湖区孤山路25号"),
        _Seed("HZ-A08", "九溪烟树", "attraction", 120.1120, 30.1960,
              ("自然风光", "户外运动"), 0, 4.5, "全天", 120, "西湖区九溪路"),
        _Seed("HZ-A09", "龙井村", "attraction", 120.1060, 30.2200,
              ("自然风光", "美食"), 0, 4.4, "全天", 90, "西湖区龙井村"),
        _Seed("HZ-A10", "京杭大运河（拱宸桥）", "attraction", 120.1410, 30.3180,
              ("人文历史", "夜生活"), 0, 4.5, "全天", 90, "拱墅区拱宸桥"),
        _Seed("HZ-A11", "良渚古城遗址公园", "attraction", 120.0230, 30.3930,
              ("人文历史", "博物馆"), 60, 4.6, "09:00-17:00", 180, "余杭区凤都路"),
        _Seed("HZ-A12", "宋城", "attraction", 120.0980, 30.1720,
              ("人文历史", "夜生活", "亲子"), 320, 4.5, "09:00-21:00", 180, "西湖区之江路148号"),
        _Seed("HZ-A13", "中国茶叶博物馆", "attraction", 120.1130, 30.2280,
              ("博物馆", "自然风光"), 0, 4.5, "09:00-17:00", 90, "西湖区龙井路88号"),
        # --- 餐饮（人均） ---
        _Seed("HZ-F01", "楼外楼（孤山店）", "food", 120.1435, 30.2540,
              ("美食", "浙菜"), 150, 4.6, "10:30-20:30", 90, "西湖区孤山路30号"),
        _Seed("HZ-F02", "知味观（湖滨店）", "food", 120.1620, 30.2520,
              ("美食", "小吃"), 60, 4.5, "08:00-21:00", 60, "上城区仁和路"),
        _Seed("HZ-F03", "绿茶餐厅（龙井路店）", "food", 120.1170, 30.2260,
              ("美食", "浙菜"), 90, 4.6, "10:30-21:30", 80, "西湖区龙井路83号"),
        _Seed("HZ-F04", "外婆家（湖滨店）", "food", 120.1630, 30.2500,
              ("美食", "浙菜"), 70, 4.4, "10:30-21:00", 70, "上城区湖滨路"),
        _Seed("HZ-F05", "新白鹿餐厅（西湖银泰店）", "food", 120.1660, 30.2480,
              ("美食", "浙菜"), 65, 4.5, "10:30-21:30", 70, "上城区延安路"),
        _Seed("HZ-F06", "弄堂里（河坊街店）", "food", 120.1690, 30.2400,
              ("美食", "杭帮菜"), 60, 4.4, "10:30-21:00", 70, "上城区河坊街"),
        _Seed("HZ-F07", "王润兴酒楼（河坊街店）", "food", 120.1685, 30.2395,
              ("美食", "杭帮菜"), 80, 4.3, "10:30-21:00", 70, "上城区河坊街"),
        _Seed("HZ-F08", "奎元馆（解放路店）", "food", 120.1660, 30.2530,
              ("美食", "面馆"), 35, 4.4, "09:00-20:30", 40, "上城区解放路"),
        _Seed("HZ-F09", "咬不得高祖生煎（吴山店）", "food", 120.1650, 30.2400,
              ("美食", "小吃"), 30, 4.3, "07:00-20:00", 40, "上城区吴山路"),
        # --- 住宿（房费/晚） ---
        _Seed("HZ-H01", "杭州青旅（西湖店）", "hotel", 120.1500, 30.2530,
              ("hostel",), 140, 4.4, "全天", 0, "西湖区北山街"),
        _Seed("HZ-H02", "全季酒店（湖滨店）", "hotel", 120.1640, 30.2510,
              ("3star",), 340, 4.5, "全天", 0, "上城区湖滨路"),
        _Seed("HZ-H03", "亚朵酒店（西湖店）", "hotel", 120.1560, 30.2500,
              ("4star",), 500, 4.6, "全天", 0, "上城区南山路"),
        _Seed("HZ-H04", "西湖国宾馆", "hotel", 120.1380, 30.2420,
              ("5star",), 1200, 4.8, "全天", 0, "西湖区杨公堤"),
        _Seed("HZ-H05", "杭州西子湖四季酒店", "hotel", 120.1300, 30.2500,
              ("5star",), 2200, 4.8, "全天", 0, "西湖区灵隐路5号"),
    ],
}

# 路线估算参数：绕行系数与平均速度
_DETOUR = {"walk": 1.15, "transit": 1.25, "driving": 1.35, "taxi": 1.30}
_SPEED_KMH = {"walk": 4.5, "transit": 18.0, "driving": 30.0, "taxi": 28.0}
_OVERHEAD_MIN = {"walk": 0, "transit": 8, "driving": 3, "taxi": 5}


def haversine_m(lng1: float, lat1: float, lng2: float, lat2: float) -> float:
    """两点球面距离（米）。"""
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def supported_cities() -> list[str]:
    """当前 Fixture 覆盖的城市列表（供 /config 与错误提示使用）。"""
    return sorted(_CITY_SEEDS)


def _to_result(seed: _Seed) -> POIResult:
    return POIResult(
        poi_id=seed.poi_id,
        name=seed.name,
        type=seed.type,
        lng=seed.lng,
        lat=seed.lat,
        rating=seed.rating,
        cost=seed.price,
        address=seed.address,
        tags=seed.tags,
        open_time=seed.open_time,
        duration_min=seed.duration_min,
    )


class FixtureMapProvider(MapProvider):
    """内置种子数据的 MapProvider，用于 M1 离线开发与测试。"""

    coordinate_system = "GCJ02"

    async def geocode(self, city: str) -> tuple[float, float, str]:
        center = _CITY_CENTERS.get(city.strip().removesuffix("市"))
        if center is None:
            raise UnsupportedDestinationError(
                f"暂不支持目的地「{city}」，当前可选：{'、'.join(supported_cities())}"
            )
        return center

    async def poi_search(
        self, keywords: str, city: str, types: str, page_size: int = 20
    ) -> list[POIResult]:
        city_key = city.strip().removesuffix("市")
        seeds = _CITY_SEEDS.get(city_key)
        if seeds is None:
            raise UnsupportedDestinationError(
                f"暂不支持目的地「{city}」，当前可选：{'、'.join(supported_cities())}"
            )

        type_set = {t.strip() for t in types.split(",") if t.strip()}
        tokens = [t for t in keywords.split() if t]
        matched: list[POIResult] = []
        for seed in seeds:
            if type_set and seed.type not in type_set:
                continue
            haystack = f"{seed.name} {' '.join(seed.tags)}"
            if tokens and not all(tok in haystack for tok in tokens):
                continue
            matched.append(_to_result(seed))

        matched.sort(key=lambda p: (-(p.rating or 0), p.poi_id))
        return matched[:page_size]

    async def poi_around(
        self, lng: float, lat: float, radius_m: int, keywords: str = ""
    ) -> list[POIResult]:
        tokens = [t for t in keywords.split() if t]
        found: list[tuple[float, POIResult]] = []
        for seeds in _CITY_SEEDS.values():
            for seed in seeds:
                distance = haversine_m(lng, lat, seed.lng, seed.lat)
                if distance > radius_m:
                    continue
                haystack = f"{seed.name} {' '.join(seed.tags)}"
                if tokens and not all(tok in haystack for tok in tokens):
                    continue
                found.append((distance, _to_result(seed)))
        found.sort(key=lambda pair: pair[0])
        return [poi for _, poi in found]

    async def poi_detail(self, poi_id: str, city: str) -> POIResult | None:
        city_key = city.strip().removesuffix("市")
        seeds = _CITY_SEEDS.get(city_key)
        if seeds is None:
            raise UnsupportedDestinationError(
                f"暂不支持目的地「{city}」，当前可选：{'、'.join(supported_cities())}"
            )
        for seed in seeds:
            if seed.poi_id == poi_id:
                return _to_result(seed)
        return None

    async def route(
        self,
        mode: str,
        from_lng: float,
        from_lat: float,
        to_lng: float,
        to_lat: float,
    ) -> RouteResult:
        if mode not in _SPEED_KMH:
            raise ValueError(f"不支持的出行方式：{mode}")

        straight = haversine_m(from_lng, from_lat, to_lng, to_lat)
        distance_m = int(round(straight * _DETOUR[mode]))
        minutes = int(round((distance_m / 1000) / _SPEED_KMH[mode] * 60)) + _OVERHEAD_MIN[mode]
        minutes = max(minutes, 1)

        # 用 6 个等分点近似折线，前端 M3 画线时可直接使用
        steps = 5
        polyline = [
            (
                round(from_lng + (to_lng - from_lng) * i / steps, 6),
                round(from_lat + (to_lat - from_lat) * i / steps, 6),
            )
            for i in range(steps + 1)
        ]
        return RouteResult(distance_m=distance_m, duration_min=minutes, polyline=polyline)

    async def static_map_bytes(
        self,
        width: int,
        height: int,
        markers: list[tuple[float, float, str]],
        polylines: list[list[tuple[float, float]]],
    ) -> bytes:
        raise NotImplementedError("FixtureMapProvider 不支持静态地图，M2/M3 由高德代理实现")

    def is_destination_supported(self, lng: float, lat: float) -> bool:
        return any(
            haversine_m(lng, lat, center[0], center[1]) <= 80_000
            for center in _CITY_CENTERS.values()
        )
