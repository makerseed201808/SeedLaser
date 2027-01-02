"""修上游 boxes.py 生成器图纸里确定的错误（不改 boxes 源码，只在 SeedLaser 里替换出错的那个方法）。

每一条都要有证据：上游的成品照片 / 源码说明这是错的，改完的图纸和实物一致。由 backend._init_generators 在登记生成器时调用。

- Arcade（街机游戏机）的侧板：上游 side() 开头在 saved_context 里用切割线多画了一圈不带圆角的「名义外形」（源码旁边写着 TODO），
  比真正的外形往里缩 10 mm。真切出来侧板会变成一个框，装配用的几十个插孔全在掉下来的那块上；上游成品照片
  （static/samples/Arcade.jpg）里侧板是整块的。这里照原样画侧板，只去掉那一圈线。
"""
import math


def _arcade_side(self, move=None):
    # 和 boxes/generators/arcade.py（release-1.2）的 Arcade.side 一样，去掉了开头 saved_context 里那一圈辅助线
    y, h = self.y, self.h
    t = self.thickness
    r = 10
    d_30 = 2 * r * math.tan(math.radians(15))

    tw, th = y + 2 * r + (self.front + t) * math.sin(math.radians(15)), h + 2 * r + (self.topback + t) / 2 ** 0.5
    if self.move(tw, th, move, True):
        return

    self.moveTo(r + (self.front + t) * math.sin(math.radians(15)), 0)

    self.fingerHolesAt(10, r + t / 2, self.bottom, 0)
    self.polyline(y, (90, r))
    self.fingerHolesAt(0.5 * t, r + t / 2, self.back, 0)
    self.fingerHolesAt(h - 40 - 40, r + t / 2, self.back, 0)

    self.polyline(h, (45, r))
    self.fingerHolesAt(0, r + t / 2, self.topback, 0)
    self.fingerHolesAt(self.topback + t / 2, r + t, self.top, 90)
    self.fingerHolesAt(self.topback, self.top + r + 1.5 * t, self.speaker, -180)
    self.polyline(self.topback + t, (90, r), self.top + 2 * t, (90, r), 100 - 2 * r, (-90, r), self.monitor_height - 2 * r - d_30, (-30, r))
    self.fingerHolesAt(-d_30 + t, r + .5 * t, self.keyboard_depth, 0)
    self.fingerHolesAt(-d_30 + 0.5 * t, r + t, self.keyback, 90)
    self.fingerHolesAt(self.keyboard_depth - d_30 + 1.5 * t, r + t, self.front, 90)
    self.polyline(self.keyboard_depth - d_30 + 2 * t, (90, r), self.front + t, (75, r))

    self.move(tw, th, move)


FIXES = {
    "Arcade": {"side": _arcade_side},
}


def apply(cls) -> None:
    """按类名替换出错的方法；没有要修的什么也不做。"""
    for attr, fn in FIXES.get(cls.__name__, {}).items():
        if getattr(cls, attr, None) is not fn:
            setattr(cls, attr, fn)
