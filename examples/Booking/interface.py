#!/usr/bin/env python
# -*- coding:utf-8 -*-
# @description: 小程序「活动预约报名」分步工具
#               流程：活动列表 -> 活动详情 -> 我要报名(选日期/场次/人数) -> 填写手机号 -> 立即报名
#
# 设计要点：
#   1. 坐标不再手写进代码，而是界面上点「录点」自动记录鼠标位置，存到 coords.json，下次启动自动回填；
#   2. 每一步都可以「从此步执行」，即从任意一步开始往后跑；
#   3. 每一步前有勾选框，取消勾选即「跳过该界面」；
#   4. 界面顶部有手机号输入框，执行到手机号步骤时自动填入。
#   5. 默认「演练模式」：走到最后「立即报名」提交前停下，不会真正报名。

import os
import sys
import json
import time
from datetime import datetime, timedelta

import tkinter as tk
import numpy as np
import cv2
import pyautogui
pyautogui.FAILSAFE = False  # 多屏/副屏(负坐标)下避免误触发 pyautogui 的 fail-safe

# ---- 保证无论从哪个目录运行都能找到 base 包，并让相对图片路径 ./imgs 生效 ----
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))  # 仓库根目录
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
os.chdir(HERE)

from base.interface import InterfaceBase
from base.config import ConfigBase
from base.mouse_control import MouseBase

'''
依赖安装（国内可用清华源）：
pip install pyautogui opencv-python pywin32 pynput -i https://pypi.tuna.tsinghua.edu.cn/simple

使用前准备：
1. 在 PC 版微信里打开该小程序，调好窗口大小（之后别改大小）
2. 用微信截图(Alt+A)吸附截取整个小程序窗口，保存为 ./imgs/2560+1600/full_screen.png
   首次运行会自动从这里裁出 top_tab_bar.png 用于定位窗口
3. 运行本程序，点「刷新窗口位置」确认显示“已置于屏幕顶层”
4. 对每一步点「录点」，3 秒内把鼠标移到对应按钮上，程序自动记录并保存坐标
5. 勾掉不想执行的步骤(跳过)，点某步的「从此步执行」或「全部执行」即可空跑验证
'''

# 流程步骤定义： (坐标键, 界面显示名, 类型)
# 类型 'phone' 表示该步点击后要输入手机号；其它为普通点击
STEPS = [
    ('活动卡片',   '① 打开活动卡片',        'click'),
    ('立即报名',   '② 详情页「立即报名」',   'click'),
    ('选择日期',   '③ 选择日期',            'click'),
    ('选择场次',   '④ 选择场次',            'click'),
    ('场次加号',   '⑤ 场次人数「+」(可跳过)', 'click'),
    ('下一步',     '⑥ 「下一步」',          'click'),
    ('手机号输入框', '⑦ 点手机号框并输入',    'phone'),
    ('确认报名',   '⑧ 「立即报名」提交',      'click'),
]

COORDS_FILE = os.path.join(HERE, 'coords.json')

# 「选择日期」→「选择场次」之间固定等待秒数（给场次列表加载留时间），不随界面“每步等待”变化
SEL_DATE_WAIT = 1.0


class Config(ConfigBase):
    def __init__(self):
        fs = './imgs/2560+1600/full_screen.png'
        tab = './imgs/2560+1600/top_tab_bar.png'
        if not os.path.exists(fs):
            raise SystemExit(
                '缺少整窗截图: ' + os.path.abspath(fs) +
                '\n请在“当前屏幕”上用微信截图(Alt+A)吸附截取小程序的可见窗口，保存到该路径。'
            )
        # 每次启动都基于最新整窗图重新裁剪顶栏，避免旧模板与新整窗图尺寸不一致
        if os.path.exists(tab):
            try:
                os.remove(tab)
            except Exception:
                pass
        super().__init__()
        # 尺寸校验：整窗图不得大于整个虚拟桌面（多屏合计），否则模板对不上
        import win32api
        vw = win32api.GetSystemMetrics(78)
        vh = win32api.GetSystemMetrics(79)
        w, h = self.game_windows_size
        if w > vw or h > vh:
            raise SystemExit(
                f'整窗截图尺寸 {w}x{h} 大于虚拟桌面 {vw}x{vh}，会导致定位失败。\n'
                '请用 Alt+A 只吸附截取“小程序窗口本身”（不是整个桌面），重新保存 full_screen.png。'
            )
        self.img_map.update({
            # 可选：报名成功标识，用于执行后校验
            # '报名成功标志': './imgs/2560+1600/booking_success.png',
        })
        self.click_gap = 1.0   # 每步点击后的基础等待秒数（网络/动画慢就调大）
        self.dry_run = True    # 演练模式默认值（界面上也可勾选切换）


class Mouse(MouseBase):
    def __init__(self, config):
        super().__init__(config)

    def write_text(self, text):
        # 手机号是纯数字，用 pyautogui 直接键入
        pyautogui.typewrite(text, interval=0.05)

    def rel_pos_from_global(self, gx, gy):
        # 把全局坐标换算成“相对小程序窗口左上角”的坐标
        if getattr(self, 'game_windows_lefttop', None) is None:
            return None
        return (gx - self.game_windows_lefttop[0], gy - self.game_windows_lefttop[1])


class Interface(InterfaceBase):
    def __init__(self):
        self.config = Config()
        self.mouse = Mouse(self.config)
        super().__init__(self.mouse, self.config)   # 创建 root、ESC 监听、执行锁

        self.coords = self.load_coords()             # 自动加载已录坐标
        self.step_enabled = {}
        self.step_status = {}

        self.build_ui()
        self.root.after(200, self.detect_windows)    # 启动即尝试定位窗口
        self.root.mainloop()

    # ---------------- 坐标持久化 ----------------
    def load_coords(self):
        try:
            with open(COORDS_FILE, 'r', encoding='utf-8') as f:
                data = json.load(f)
            return {k: (int(v[0]), int(v[1])) for k, v in data.items()}
        except Exception:
            return {}

    def save_coords(self):
        try:
            with open(COORDS_FILE, 'w', encoding='utf-8') as f:
                json.dump(self.coords, f, ensure_ascii=False, indent=2)
        except Exception as e:
            self.text_write(f'坐标保存失败: {e}')

    # ---------------- 界面构建 ----------------
    def build_ui(self):
        self.root.title('活动预约报名工具')
        self.root.configure(bg='#efefef')

        # 顶部：手机号 + 演练模式
        top = tk.Frame(self.root, bg='#efefef')
        top.pack(pady=8)
        tk.Label(top, text='手机号:', bg='#efefef').pack(side='left')
        self.phone_var = tk.StringVar(value='13800138000')
        tk.Entry(top, textvariable=self.phone_var, width=16).pack(side='left', padx=4)

        tk.Label(top, text='每步等待(秒):', bg='#efefef').pack(side='left', padx=(12, 0))
        self.gap_var = tk.StringVar(value=str(self.config.click_gap))
        tk.Entry(top, textvariable=self.gap_var, width=6).pack(side='left', padx=4)

        self.dry_var = tk.BooleanVar(value=self.config.dry_run)
        tk.Checkbutton(self.root, text='演练模式(走到提交前停下，不真正报名)',
                       variable=self.dry_var, bg='#efefef').pack()

        # 定时预约（卡点自动报名）——可视化时间选择：年月日 时分秒
        now = datetime.now()
        self.spin = {}

        self.tf = tk.Frame(self.root, bg='#efefef')
        self.tf.pack(pady=6)

        def add_spin(name, from_, to, value, width=3):
            v = tk.StringVar(value=str(value))
            tk.Spinbox(self.tf, from_=from_, to=to, textvariable=v, width=width,
                       wrap=True, justify='center').pack(side='left', padx=1)
            self.spin[name] = v

        tk.Label(self.tf, text='预约时间:', bg='#efefef').pack(side='left')
        add_spin('year', 2024, 2099, now.year, 5)
        tk.Label(self.tf, text='-', bg='#efefef').pack(side='left')
        add_spin('month', 1, 12, now.month)
        tk.Label(self.tf, text='-', bg='#efefef').pack(side='left')
        add_spin('day', 1, 31, now.day)
        tk.Label(self.tf, text=' ', bg='#efefef').pack(side='left')
        add_spin('hour', 0, 23, now.hour)
        tk.Label(self.tf, text=':', bg='#efefef').pack(side='left')
        add_spin('minute', 0, 59, now.minute)
        tk.Label(self.tf, text=':', bg='#efefef').pack(side='left')
        add_spin('second', 0, 59, now.second)

        tf2 = tk.Frame(self.root, bg='#efefef')
        tf2.pack(pady=2)
        tk.Button(tf2, text='现在', width=6, command=self._set_now).pack(side='left', padx=2)
        tk.Button(tf2, text='+1分钟', width=7, command=lambda: self._shift(60)).pack(side='left', padx=2)
        tk.Button(tf2, text='+5分钟', width=7, command=lambda: self._shift(300)).pack(side='left', padx=2)
        tk.Button(tf2, text='定时预约报名', width=12,
                  command=lambda: self.start_thread(self.wrapper, self.scheduled_booking)).pack(side='left', padx=6)

        # 步骤表
        gridf = tk.Frame(self.root, bg='#efefef')
        gridf.pack(pady=6, padx=8)
        for i, (key, name, typ) in enumerate(STEPS):
            var = tk.BooleanVar(value=True)
            self.step_enabled[key] = var
            tk.Checkbutton(gridf, text=name, variable=var, anchor='w', width=22,
                           bg='#efefef').grid(row=i, column=0, sticky='w', pady=1)
            tk.Button(gridf, text='录点', width=6,
                      command=lambda k=key, n=name: self.record_step(k, n)).grid(row=i, column=1, padx=3)
            tk.Button(gridf, text='从此步执行', width=9,
                      command=lambda k=key: self.start_thread(self.wrapper, self.run_from_step, k)
                      ).grid(row=i, column=2, padx=3)
            lb = tk.Label(gridf, text='', width=14, anchor='w', bg='#efefef')
            lb.grid(row=i, column=3, sticky='w')
            self.step_status[key] = lb

        # 控制按钮
        btnf = tk.Frame(self.root, bg='#efefef')
        btnf.pack(pady=8)
        tk.Button(btnf, text='刷新窗口位置', width=12, command=self.detect_windows).pack(side='left', padx=4)
        tk.Button(btnf, text='全部执行', width=10,
                  command=lambda: self.start_thread(self.wrapper, self.run_from_step, STEPS[0][0])
                  ).pack(side='left', padx=4)
        tk.Button(btnf, text='停止[ESC]', width=10,
                  command=lambda: self.start_thread(self.wrapper, self.stop_process)
                  ).pack(side='left', padx=4)

        # 底部提示框（base.text_write 依赖 self.text_show）
        self.text_show = tk.Text(self.root, width=46, height=2)
        self.text_show.pack(pady=8, padx=8)

        # 回填已有坐标的状态
        for key, _, _ in STEPS:
            self.refresh_status(key)

    def refresh_status(self, key):
        if key in self.coords:
            self.step_status[key].config(text=str(self.coords[key]))
        else:
            self.step_status[key].config(text='未录点')

    # ---------------- 定位窗口（延时 3 秒，给用户把小程序切到前台的时间） ----------------
    def detect_windows(self):
        if self.executing:
            self.text_write('任务执行中，请稍后再定位')
            return
        self.text_write('3 秒内把小程序点到前台、并确保没被本程序窗口遮挡...')
        self.root.after(3000, self._do_locate)

    def _do_locate(self):
        from PIL import ImageGrab
        import win32api
        vx = win32api.GetSystemMetrics(76)   # 虚拟桌面左上角 x（扩展屏在左时为负）
        vy = win32api.GetSystemMetrics(77)
        try:
            img = ImageGrab.grab(all_screens=True)   # 截整个虚拟桌面，覆盖所有显示器
            img = cv2.cvtColor(np.asarray(img), cv2.COLOR_RGB2BGR)
        except Exception as e:
            self.text_write(f'截屏失败: {e}')
            return
        tab = cv2.imread(self.config.img_map['顶部标签栏'], cv2.IMREAD_COLOR)
        if tab is None or tab.shape[0] > img.shape[0] or tab.shape[1] > img.shape[1]:
            self.text_write('顶栏模板尺寸异常，请用 Alt+A 截取小程序窗口本身作为 full_screen.png')
            return
        res = cv2.matchTemplate(img, tab, cv2.TM_CCOEFF_NORMED)
        _, max_val, _, max_loc = cv2.minMaxLoc(res)
        if max_val >= 0.8:
            # 拼图左上对应虚拟桌面左上 (vx,vy)，换算成虚拟桌面绝对坐标供点击使用
            self.mouse.game_windows_lefttop = (vx + int(max_loc[0]), vy + int(max_loc[1]))
            self.text_write(f'已定位小程序窗口 (匹配度 {max_val:.2f})')
        else:
            try:
                ImageGrab.grab(all_screens=True).save('last_locate.png')
            except Exception:
                pass
            self.text_write(f'定位失败，匹配度仅 {max_val:.2f}；已存 last_locate.png')

    # ---------------- 录点（自动记录并回填） ----------------
    def record_step(self, key, name):
        if getattr(self.mouse, 'game_windows_lefttop', None) is None:
            self.text_write('窗口未定位，请先点「刷新窗口位置」')
            return
        if self.executing:
            self.text_write('请先等当前任务结束或按停止键')
            return
        self.text_write(f'3 秒内把鼠标移到「{name}」按钮中央，停住别动...')
        self.root.after(3000, lambda: self._save_point(key, name))

    def _save_point(self, key, name):
        gx, gy = pyautogui.position()
        rel = self.mouse.rel_pos_from_global(gx, gy)
        if rel is None:
            self.text_write('窗口未定位，录点失败')
            return
        self.coords[key] = (int(rel[0]), int(rel[1]))
        self.save_coords()            # 自动保存到 coords.json
        self.refresh_status(key)      # 自动回填到界面
        self.text_write(f'已记录「{name}」= {self.coords[key]}')

    # ---------------- 执行（可从任意步骤开始 / 可跳过） ----------------
    def run_from_step(self, start_key):
        if getattr(self.mouse, 'game_windows_lefttop', None) is None:
            self.text_write('窗口未定位，请先点「刷新窗口位置」')
            return
        keys = [s[0] for s in STEPS]
        if start_key not in keys:
            self.text_write('无效的起始步骤')
            return

        start_i = keys.index(start_key)
        phone = self.phone_var.get().strip()
        dry = self.dry_var.get()
        try:
            gap = float(self.gap_var.get())   # 界面可实时调整每步等待
        except Exception:
            gap = self.config.click_gap
        start_name = next(n for k, n, _ in STEPS if k == start_key)
        self.text_write(f'▶ 从「{start_name}」开始执行...')

        for i in range(start_i, len(STEPS)):
            key, name, typ = STEPS[i]
            if self.exit():
                self.text_write('已停止')
                return
            if not self.step_enabled[key].get():
                self.text_write(f'跳过「{name}」')
                if self.exit(0.3):
                    self.text_write('已停止'); return
                continue
            if key == '确认报名' and dry:
                self.text_write('演练模式：到提交前停止，未真正报名')
                return
            pos = self.coords.get(key)
            if pos is None:
                self.text_write(f'「{name}」未录点，跳过')
                if self.exit(0.3):
                    self.text_write('已停止'); return
                continue

            self.mouse.click(pos)
            # 「选择日期」后固定等 SEL_DATE_WAIT 秒（等场次列表加载），其余步骤用界面可调的 gap
            wait = SEL_DATE_WAIT if key == '选择日期' else gap
            if self.exit(wait):
                self.text_write('已停止'); return

            if typ == 'phone':
                if phone:
                    self.mouse.write_text(phone)
                    if self.exit(0.5):
                        self.text_write('已停止'); return
                else:
                    self.text_write('手机号为空，已跳过输入')

        self.text_write('执行完成（演练模式未提交）' if dry else '执行完成')

    # ---------------- 定时预约报名（卡点自动执行） ----------------
    def _fill_spin(self, dt):
        self.spin['year'].set(dt.year)
        self.spin['month'].set(dt.month)
        self.spin['day'].set(dt.day)
        self.spin['hour'].set(dt.hour)
        self.spin['minute'].set(dt.minute)
        self.spin['second'].set(dt.second)

    def _read_spin(self):
        try:
            return datetime(int(self.spin['year'].get()), int(self.spin['month'].get()),
                            int(self.spin['day'].get()), int(self.spin['hour'].get()),
                            int(self.spin['minute'].get()), int(self.spin['second'].get()))
        except Exception:
            return None

    def _set_now(self):
        self._fill_spin(datetime.now())

    def _shift(self, seconds):
        base = self._read_spin() or datetime.now()
        self._fill_spin(base + timedelta(seconds=seconds))

    def scheduled_booking(self):
        target = self._read_spin()
        if target is None:
            self.text_write('时间无效，请检查年月日时分秒')
            return
        if target <= datetime.now():
            self.text_write('预约时间需晚于当前时间')
            return
        self.text_write(f'已设定 {target:%Y-%m-%d %H:%M:%S} 自动报名，等待中...（ESC 取消）')
        while True:
            left = (target - datetime.now()).total_seconds()
            if left <= 0:
                break
            self.text_write(f'倒计时 {int(left)} 秒 → {target:%H:%M:%S}')
            if self.exit(1):   # 每秒检查 ESC/停止
                self.text_write('已取消定时预约')
                return
        self.text_write('到达预约时间，开始报名！')
        self.run_from_step(STEPS[0][0])


if __name__ == '__main__':
    main_interface = Interface()
