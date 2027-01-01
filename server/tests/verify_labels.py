"""Exercise a changing owner-drawn menu through the public stdio tools."""
import asyncio
from flow import tools
from mouse_pad import MousePad, gui, wc, win32api


class MenuPad(MousePad):
    stage = 0

    def _proc(self, hwnd, msg, wp, lp):
        if msg == wc.WM_PAINT:
            dc, ps = gui.BeginPaint(hwnd)
            try:
                gui.FillRect(dc, (0,0,600,300), gui.GetStockObject(wc.WHITE_BRUSH))
                gui.SetBkMode(dc, wc.TRANSPARENT)
                gui.DrawText(dc,"Edit     View     Help",-1,(40,40,540,80),wc.DT_LEFT)
                gui.DrawText(dc,"Repeat",-1,(405,80,565,116),wc.DT_LEFT)
                gui.DrawText(dc,"Repeat",-1,(405,212,565,252),wc.DT_LEFT)
                if self.stage:
                    gui.DrawText(dc,"Show Vortex Wake Lines",-1,(90,115,540,165),wc.DT_LEFT)
                if self.stage == 2:
                    gui.DrawText(dc,"Applied",-1,(90,205,500,255),wc.DT_LEFT)
            finally:
                gui.EndPaint(hwnd, ps)
            return 0
        if msg == wc.WM_LBUTTONUP:
            x,y = lp & 65535, (lp >> 16) & 65535
            if self.stage == 0 and 82 <= x < 165 and 40 <= y < 75:
                self.menu_requested = True
            elif self.stage == 1 and 90 <= x < 360 and 115 <= y < 153:
                self.stage = 2
                gui.InvalidateRect(hwnd,None,True)
        return super()._proc(hwnd,msg,wp,lp)


async def main():
    async with tools() as call:
        with MenuPad(restore_cursor=False) as pad:
            d = await call("get_window_state",hwnd=pad.hwnd,include_text=False,ocr=True,view="focus")
            before = win32api.GetCursorPos()
            args = dict(state_id=d["state_id"])
            found = await call("ocr_find", **args, text="View")
            assert found["count"] == 1, d["ocr"]
            x,y = (found["matches"][0][axis] for axis in ("x","y"))
            assert (await call("ocr_find",**args, text="view",region=[x-25,y-15,50,30]))["count"] == 1
            assert (await call("ocr_find",**args, text="View",region=[0,0,20,20]))["count"] == 0
            repeats = await call("ocr_find",**args,text="Repeat")
            assert repeats["count"] == 2, d["ocr"]
            numbered = await call("ocr_find",**args,text="Repeat",match_index=1)
            assert numbered["matches"] == repeats["matches"][1:]
            await call("window_action",**args,action="click_text",text="Repeat",error="ambiguous")
            await call("window_action",**args,action="click_text",text="Missing",error="not found")
            r = await call("window_action",**args,action="hover_text",text="View")
            assert r["delivery_warning"] == "no_observed_effect" and not pad.stage
            print("PASS OCR sub-line lookup, region, missing label, guarded hover and inconclusive delivery warning")

            async def reveal():
                for _ in range(150):
                    if getattr(pad,"menu_requested",False):
                        await asyncio.sleep(.3)
                        pad.stage = 1
                        gui.InvalidateRect(pad.hwnd,None,True)
                        return
                    await asyncio.sleep(.01)

            job = asyncio.create_task(reveal())
            try:
                b = await call("window_batch",state_id=r["state_id"],steps=[
                    dict(action="click_text",text="View"),
                    dict(action="wait_for_text",text="Show Vortex Wake Lines",timeout_ms=2500),
                    dict(action="click_text",text="Show Vortex Wake Lines", expect=dict(text="Applied"))])
                assert b["ok"] and pad.stage==2, (b.get("reason"),b["steps"],b.get("ocr"),pad.events[:6])
                assert len([e for e in pad.events if e[1]=="left+"])==2
                assert before==win32api.GetCursorPos()
                print("PASS one batch opened View, waited for delayed OCR, clicked the new label and verified Applied")
                d = await call("window_batch",state_id=b["state_id"],steps=[
                    dict(action="wait_for_text",text="Never Visible",timeout_ms=160),
                    dict(action="click_text",text="View")])
                assert not d["ok"] and len(d["steps"])==1
                assert len([e for e in pad.events if e[1]=="left+"])==2
                print("PASS timed out wait blocked the following click")
            finally:
                await job


if __name__ == "__main__":
    asyncio.run(main())
