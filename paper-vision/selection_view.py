"""沿用旧纸面工具的等比显示逻辑；鼠标坐标先去留白/缩放，再交给几何层。"""
import tkinter as tk

import cv2
import numpy as np
from PIL import Image, ImageTk

from geometry import ViewTransform


class ImagePanel(tk.Canvas):
    def __init__(self, parent, paint):
        super().__init__(parent,bg='#e9edf2',highlightthickness=0,cursor='crosshair',width=360,height=400)
        self.paint = paint
        self.array = self.pil = self.photo = self.transform = None
        self.bind('<Configure>',lambda event:self.redraw())

    def set_image(self, array):
        if array is not self.array:
            self.array = array
            self.pil = None if array is None else Image.fromarray(cv2.cvtColor(array,cv2.COLOR_BGR2RGB))
        self.redraw()

    def redraw(self):
        self.delete('all')
        if self.pil is None:
            self.photo = self.transform = None
            self.create_text(max(1,self.winfo_width())/2,max(1,self.winfo_height())/2,
                text='先选择有候选的照片，再点“展开并框题”',fill='#46566b')
            return
        self.transform = ViewTransform(self.pil.size,(self.winfo_width(),self.winfo_height()))
        self.photo = ImageTk.PhotoImage(self.pil.resize(self.transform.draw_size,Image.Resampling.LANCZOS))
        self.create_image(*self.transform.offset,image=self.photo,anchor='nw')
        self.paint()

    def polygon(self, points, **kwargs):
        if self.transform is not None and points is not None:
            flat = np.array([self.transform.to_view(p) for p in points]).ravel().tolist()
            self.create_polygon(*flat,fill='',tags='annotation',**kwargs)
