"""Run Blender frame work on timer events without a server dependency."""

import bpy


PROGRESS_WIDTH = 15


class FrameProgress:
    active = []

    def __init__(self, frames, count, label):
        self.frames = frames
        self.count = count
        self.label = label
        self.index = 0
        self.timer = None
        self.draw = None

    def start(self, operator, context):
        if bpy.app.background:
            for _ in self.frames:
                pass
            return {"FINISHED"}
        self.window = context.window
        self.manager = context.window_manager

        def draw(header, context):
            if context.window != self.window:
                return
            if next(task for task in self.active if task.window == self.window) is self:
                row = header.layout.row(align=True)
                row.ui_units_x = PROGRESS_WIDTH
                label = bpy.app.translations.pgettext_iface(self.label)
                row.progress(factor=self.index / self.count, type="BAR",
                             text=f"{label} {self.index}/{self.count}")

        try:
            self.timer = self.manager.event_timer_add(0.01, window=self.window)
            bpy.types.STATUSBAR_HT_header.append(draw)
            self.draw = draw
            self.active.append(self)
            self.manager.modal_handler_add(operator)
        except Exception:
            self.close()
            raise

        operator._progress = self
        return {"RUNNING_MODAL"}

    def modal(self, operator, event):
        if event.type != "TIMER" or getattr(event, "timer", self.timer) != self.timer:
            return {"PASS_THROUGH"}
        try:
            next(self.frames)
        except StopIteration:
            status = {"FINISHED"}
        except Exception as error:
            operator.report({"ERROR"}, str(error))
            status = {"CANCELLED"}
        else:
            self.index += 1
            if self.window:
                self.window.workspace.status_text_set_internal(None)
            return {"RUNNING_MODAL"}
        self.close()
        operator._progress = None
        return status

    def close(self):
        if self.draw:
            bpy.types.STATUSBAR_HT_header.remove(self.draw)
            self.draw = None
            self.active.remove(self)
        if self.timer is not None:
            try:
                self.manager.event_timer_remove(self.timer)
            except (ReferenceError, RuntimeError):
                pass
            self.timer = None
        self.frames.close()
        if self.window:
            self.window.workspace.status_text_set_internal(None)
