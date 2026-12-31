"""Real WM_POINTER events on an owned pad. No mouse fallback."""
import asyncio
import ctypes
from flow import tools
from mouse_pad import MousePad, win_core


class TouchPad(MousePad):
    def __init__(self):
        super().__init__(restore_cursor=False)
        self.touch = []

    def _proc(self, hwnd, msg, wp, lp):
        if msg in (0x245,0x246,0x247):
            kind = ctypes.c_uint32()
            if win_core.user32.GetPointerType(wp & 0xffff,ctypes.byref(kind)) and kind.value == 2:
                self.touch.append((msg,wp & 0xffff,ctypes.c_short(lp & 65535).value))
                return 0
        return super()._proc(hwnd,msg,wp,lp)


async def main():
    async with tools() as call:
        with TouchPad() as pad:
            async def send(d, contacts, **kw):
                return await call("window_action",state_id=d["state_id"],screenshot_id=d["screenshot"]["id"],
                                  action="touch",contacts=contacts,**kw)
            d = await call("get_window_state", hwnd=pad.hwnd,include_text=False)
            await send(d,[[[115,100]]],error="system")
            assert not pad.touch
            d = await call("get_window_state", hwnd=pad.hwnd,include_text=False,activate=True,pointer_mode="system")
            await send(d,[[[100,115],[950,100]]],error="outside")
            assert not pad.touch
            d = await call("get_window_state", hwnd=pad.hwnd,include_text=False,activate=True,pointer_mode="system")
            d = await send(d,[[[115,100]]])
            await asyncio.sleep(.04)
            assert [m for m,_,_ in pad.touch if m!=0x245] == [0x246,0x247],pad.touch
            pad.touch.clear()
            d = await send(d,[[[250,156],[168,156]],[[340,156],[420,156]]],duration_ms=200,pressure=550)
            await asyncio.sleep(.05)
            starts = {i:x for m,i,x in pad.touch if m==0x246}
            ends = {i:x for m,i,x in pad.touch if m==0x247}
            assert len(starts)==2 and starts.keys()==ends.keys(),pad.touch
            assert sorted(ends[i]-starts[i] for i in starts) == [-82,80],pad.touch
            assert d["result"]["contacts"]==2
            print("PASS guarded system touch tap and two contact spread, WM_POINTER events",len(pad.touch))


if __name__ == "__main__":
    asyncio.run(main())
