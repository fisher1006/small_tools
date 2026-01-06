#!/usr/bin/env python3
"""
题目填充工具 Demo
功能：从 PDF 提取题目，填充到模板图片中
方案：将 PDF 页面渲染成图片，按 Problem 标题位置裁剪
"""

import sys
import os
import re
from dataclasses import dataclass, field
from typing import List, Tuple, Optional
from io import BytesIO

from PyQt5.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QPushButton, QLabel, QFileDialog, QScrollArea, QMessageBox,
    QGroupBox
)
from PyQt5.QtGui import QPixmap, QImage
from PyQt5.QtCore import Qt

from PIL import Image
import fitz  # PyMuPDF


@dataclass
class Problem:
    """一道题目"""
    number: int
    image: Image.Image  # 题目的图片


@dataclass
class FillRegion:
    """模板中的填充区域"""
    x: int
    y: int
    width: int
    height: int
    padding: int = 20


class PDFParser:
    """PDF 解析器 - 将 PDF 渲染成图片并按题目裁剪"""
    
    def __init__(self, pdf_path: str):
        self.doc = fitz.open(pdf_path)
        self.problems: List[Problem] = []
        self.dpi = 250  # 渲染 DPI（提高清晰度）
    
    def parse(self) -> List[Problem]:
        """解析 PDF，提取所有题目（从所有页面）"""
        self.problems = []
        
        for page_num in range(len(self.doc)):
            page = self.doc[page_num]
            
            # 找出这一页的所有 Problem 标题位置
            problem_positions = self._find_problem_positions(page)
            
            if not problem_positions:
                continue
            
            # 将页面渲染成图片
            page_image = self._render_page(page)
            page_height = page_image.height
            
            # 按 Problem 位置裁剪
            for i, (prob_num, y_start, y_title_end) in enumerate(problem_positions):
                # 确定结束位置
                if i + 1 < len(problem_positions):
                    y_end = problem_positions[i + 1][1]
                else:
                    # 最后一题，找 Solution 或页面底部
                    y_end = self._find_solution_position(page, y_start)
                    if y_end is None:
                        y_end = page.rect.height
                
                # 在当前题目区域内查找 Solution（可能在下一题之前就有）
                solution_in_region = self._find_solution_in_region(page, y_title_end, y_end)
                if solution_in_region is not None:
                    y_end = solution_in_region  # 在 Solution 之前截断
                
                # 转换为图片坐标（从标题下方开始，移除 Problem X 标题）
                scale = self.dpi / 72.0
                img_y_start = max(0, int(y_title_end * scale) + 2)  # 从标题下方开始
                img_y_end = min(page_height, int(y_end * scale) - 5)  # 不包含 Solution，多留一点边距
                
                if img_y_end - img_y_start < 30:
                    continue
                
                # 裁剪题目区域
                problem_img = page_image.crop((0, img_y_start, page_image.width, img_y_end))
                
                # 裁剪左右空白和底部空白
                problem_img = self._trim_image(problem_img)
                
                if problem_img.height > 20:  # 确保有内容
                    self.problems.append(Problem(number=prob_num, image=problem_img))
        
        # 按题号排序
        self.problems.sort(key=lambda p: p.number)
        return self.problems
    
    def _find_problem_positions(self, page) -> List[Tuple[int, float, float]]:
        """找出页面中所有 Problem 标题的位置，返回 (题号, y_start, y_end)"""
        blocks = page.get_text('blocks')
        positions = []
        
        pattern = re.compile(r'^Problem\s+(\d+)\s*$')
        
        for block in blocks:
            text = block[4].strip() if len(block) > 4 else ''
            match = pattern.match(text)
            if match:
                prob_num = int(match.group(1))
                y_start = block[1]  # y0 坐标
                y_end = block[3]    # y1 坐标（标题底部）
                positions.append((prob_num, y_start, y_end))
        
        # 按 y 坐标排序
        positions.sort(key=lambda x: x[1])
        return positions
    
    def _find_solution_position(self, page, after_y: float) -> Optional[float]:
        """找出指定位置之后的第一个 Solution 位置"""
        blocks = page.get_text('blocks')
        solutions = []
        
        for block in blocks:
            text = block[4].strip() if len(block) > 4 else ''
            y = block[1]
            # 匹配 "Solution" 开头的文本（可能有后续内容）
            if text.startswith('Solution') and y > after_y + 20:
                solutions.append(y)
        
        if solutions:
            return min(solutions)  # 返回最近的 Solution
        return None
    
    def _find_solution_in_region(self, page, y_start: float, y_end: float) -> Optional[float]:
        """在指定区域内查找 Solution 的位置"""
        blocks = page.get_text('blocks')
        
        for block in blocks:
            text = block[4].strip() if len(block) > 4 else ''
            y = block[1]
            if text.startswith('Solution') and y_start < y < y_end:
                return y
        return None
    
    def _render_page(self, page) -> Image.Image:
        """将 PDF 页面渲染成图片"""
        mat = fitz.Matrix(self.dpi / 72.0, self.dpi / 72.0)
        pix = page.get_pixmap(matrix=mat, alpha=False)
        
        img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
        return img
    
    def _trim_image(self, img: Image.Image, threshold: int = 250) -> Image.Image:
        """裁剪图片的空白边缘（左右和底部）"""
        width, height = img.size
        
        # 找左边界
        left = 0
        for x in range(width):
            has_content = False
            for y in range(0, height, 5):
                pixel = img.getpixel((x, y))
                if any(c < threshold for c in pixel[:3]):
                    has_content = True
                    break
            if has_content:
                left = max(0, x - 10)
                break
        
        # 找右边界
        right = width
        for x in range(width - 1, -1, -1):
            has_content = False
            for y in range(0, height, 5):
                pixel = img.getpixel((x, y))
                if any(c < threshold for c in pixel[:3]):
                    has_content = True
                    break
            if has_content:
                right = min(width, x + 10)
                break
        
        # 找底部边界（移除底部空白和 Solution 残留）
        bottom = height
        for y in range(height - 1, -1, -1):
            has_content = False
            for x in range(0, width, 10):
                pixel = img.getpixel((x, y))
                if any(c < threshold for c in pixel[:3]):
                    has_content = True
                    break
            if has_content:
                bottom = min(height, y + 10)
                break
        
        if right > left and bottom > 10:
            return img.crop((left, 0, right, bottom))
        return img
    
    def close(self):
        self.doc.close()


class TemplateRenderer:
    """模板渲染器"""
    
    # 预设的模板配置（2x2 四格布局）
    DEFAULT_REGIONS = [
        FillRegion(x=30, y=70, width=1100, height=620, padding=15),
        FillRegion(x=1155, y=70, width=1100, height=620, padding=15),
        FillRegion(x=30, y=890, width=1100, height=620, padding=15),
        FillRegion(x=1155, y=890, width=1100, height=620, padding=15),
    ]
    
    def __init__(self, template_path: str):
        self.template = Image.open(template_path).convert("RGB")
        self.regions = self.DEFAULT_REGIONS.copy()
    
    def fill_template(self, problems: List[Problem]) -> List[Image.Image]:
        """将题目填充到模板中，每个区域一道题"""
        results = []
        regions_per_page = len(self.regions)
        
        # 计算需要多少页
        total_pages = (len(problems) + regions_per_page - 1) // regions_per_page
        
        for page_idx in range(total_pages):
            # 复制模板
            page = self.template.copy()
            
            # 填充这一页的题目
            start_idx = page_idx * regions_per_page
            end_idx = min(start_idx + regions_per_page, len(problems))
            
            for i, problem_idx in enumerate(range(start_idx, end_idx)):
                region = self.regions[i]
                problem = problems[problem_idx]
                
                # 缩放题目图片以适应区域
                rendered = self._fit_to_region(problem.image, region)
                
                # 粘贴到模板
                paste_x = region.x + region.padding
                paste_y = region.y + region.padding
                page.paste(rendered, (paste_x, paste_y))
            
            results.append(page)
        
        return results
    
    def _fit_to_region(self, img: Image.Image, region: FillRegion) -> Image.Image:
        """将图片缩放以适应区域"""
        max_width = region.width - 2 * region.padding
        max_height = region.height - 2 * region.padding
        
        # 计算缩放比例
        ratio = min(max_width / img.width, max_height / img.height, 1.0)
        
        if ratio < 1.0:
            new_width = int(img.width * ratio)
            new_height = int(img.height * ratio)
            img = img.resize((new_width, new_height), Image.Resampling.LANCZOS)
        
        # 创建白色背景画布
        canvas = Image.new("RGB", (max_width, max_height), (255, 255, 255))
        
        # 居中粘贴（或左上对齐）
        canvas.paste(img, (0, 0))
        
        return canvas


def pil_to_qpixmap(pil_image: Image.Image) -> QPixmap:
    """PIL Image 转 QPixmap"""
    if pil_image.mode != "RGB":
        pil_image = pil_image.convert("RGB")
    
    data = pil_image.tobytes("raw", "RGB")
    qimage = QImage(data, pil_image.width, pil_image.height, 
                    pil_image.width * 3, QImage.Format_RGB888)
    return QPixmap.fromImage(qimage)


class MainWindow(QMainWindow):
    """主窗口"""
    
    def __init__(self):
        super().__init__()
        self.setWindowTitle("教具答题卡制作")
        self.setGeometry(100, 100, 1200, 850)
        
        self.pdf_path = None
        self.template_path = None
        self.problems = []
        self.result_images = []
        self.current_page = 0
        
        self._init_ui()
    
    def _init_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        layout = QVBoxLayout(central)
        
        # 文件选择区
        file_group = QGroupBox("文件选择")
        file_layout = QVBoxLayout(file_group)
        
        # PDF 选择
        pdf_row = QHBoxLayout()
        pdf_row.addWidget(QLabel("PDF 文件:"))
        self.pdf_label = QLabel("未选择")
        self.pdf_label.setStyleSheet("color: gray;")
        pdf_row.addWidget(self.pdf_label, 1)
        pdf_btn = QPushButton("选择 PDF")
        pdf_btn.clicked.connect(self._select_pdf)
        pdf_row.addWidget(pdf_btn)
        file_layout.addLayout(pdf_row)
        
        # 模板选择
        tpl_row = QHBoxLayout()
        tpl_row.addWidget(QLabel("模板文件:"))
        self.template_label = QLabel("未选择")
        self.template_label.setStyleSheet("color: gray;")
        tpl_row.addWidget(self.template_label, 1)
        tpl_btn = QPushButton("选择模板")
        tpl_btn.clicked.connect(self._select_template)
        tpl_row.addWidget(tpl_btn)
        file_layout.addLayout(tpl_row)
        
        layout.addWidget(file_group)
        
        # 操作按钮
        btn_layout = QHBoxLayout()
        self.gen_btn = QPushButton("生成预览")
        self.gen_btn.clicked.connect(self._generate)
        self.gen_btn.setStyleSheet("font-weight: bold; padding: 8px 20px;")
        btn_layout.addWidget(self.gen_btn)
        
        self.save_btn = QPushButton("保存结果")
        self.save_btn.clicked.connect(self._save)
        self.save_btn.setEnabled(False)
        btn_layout.addWidget(self.save_btn)
        
        self.status_label = QLabel("")
        self.status_label.setStyleSheet("color: green;")
        btn_layout.addWidget(self.status_label, 1)
        
        # 翻页按钮
        self.prev_btn = QPushButton("◀ 上一页")
        self.prev_btn.clicked.connect(self._prev_page)
        self.prev_btn.setEnabled(False)
        btn_layout.addWidget(self.prev_btn)
        
        self.page_label = QLabel("")
        self.page_label.setStyleSheet("font-weight: bold;")
        btn_layout.addWidget(self.page_label)
        
        self.next_btn = QPushButton("下一页 ▶")
        self.next_btn.clicked.connect(self._next_page)
        self.next_btn.setEnabled(False)
        btn_layout.addWidget(self.next_btn)
        
        layout.addLayout(btn_layout)
        
        # 预览区
        preview_group = QGroupBox("预览")
        preview_layout = QVBoxLayout(preview_group)
        
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setAlignment(Qt.AlignCenter)
        
        self.preview_label = QLabel()
        self.preview_label.setAlignment(Qt.AlignCenter)
        scroll.setWidget(self.preview_label)
        
        preview_layout.addWidget(scroll)
        layout.addWidget(preview_group, 1)
    
    def _select_pdf(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "选择 PDF 文件", "",
            "PDF 文件 (*.pdf);;所有文件 (*.*)"
        )
        if path:
            self.pdf_path = path
            self.pdf_label.setText(os.path.basename(path))
            self.pdf_label.setStyleSheet("color: black;")
    
    def _select_template(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "选择模板图片", "",
            "图片文件 (*.png *.jpg *.jpeg);;所有文件 (*.*)"
        )
        if path:
            self.template_path = path
            self.template_label.setText(os.path.basename(path))
            self.template_label.setStyleSheet("color: black;")
    
    def _generate(self):
        if not self.pdf_path:
            QMessageBox.warning(self, "错误", "请先选择 PDF 文件")
            return
        if not self.template_path:
            QMessageBox.warning(self, "错误", "请先选择模板文件")
            return
        
        try:
            self.status_label.setText("正在解析 PDF...")
            self.status_label.setStyleSheet("color: blue;")
            QApplication.processEvents()
            
            # 解析 PDF
            parser = PDFParser(self.pdf_path)
            self.problems = parser.parse()
            parser.close()
            
            if not self.problems:
                QMessageBox.warning(self, "警告", "未能从 PDF 中提取到题目\n请确保 PDF 中包含 'Problem X' 格式的标题")
                return
            
            self.status_label.setText(f"找到 {len(self.problems)} 道题目，正在渲染...")
            QApplication.processEvents()
            
            # 渲染到模板
            renderer = TemplateRenderer(self.template_path)
            self.result_images = renderer.fill_template(self.problems)
            
            self.current_page = 0
            self._update_preview()
            
            self.save_btn.setEnabled(True)
            self.status_label.setText(f"生成完成！{len(self.problems)} 道题，共 {len(self.result_images)} 页")
            self.status_label.setStyleSheet("color: green;")
            
        except Exception as e:
            QMessageBox.critical(self, "错误", f"生成失败: {str(e)}")
            self.status_label.setText("生成失败")
            self.status_label.setStyleSheet("color: red;")
            import traceback
            traceback.print_exc()
    
    def _update_preview(self):
        if not self.result_images:
            return
        
        img = self.result_images[self.current_page]
        
        # 缩放以适应窗口
        preview = img.copy()
        max_w, max_h = 1100, 750
        ratio = min(max_w / preview.width, max_h / preview.height)
        new_size = (int(preview.width * ratio), int(preview.height * ratio))
        preview = preview.resize(new_size, Image.Resampling.LANCZOS)
        
        pixmap = pil_to_qpixmap(preview)
        self.preview_label.setPixmap(pixmap)
        
        # 更新翻页状态
        total = len(self.result_images)
        self.page_label.setText(f"第 {self.current_page + 1} / {total} 页")
        self.prev_btn.setEnabled(self.current_page > 0)
        self.next_btn.setEnabled(self.current_page < total - 1)
    
    def _prev_page(self):
        if self.current_page > 0:
            self.current_page -= 1
            self._update_preview()
    
    def _next_page(self):
        if self.current_page < len(self.result_images) - 1:
            self.current_page += 1
            self._update_preview()
    
    def _save(self):
        if not self.result_images:
            QMessageBox.warning(self, "错误", "请先生成结果")
            return
        
        save_dir = QFileDialog.getExistingDirectory(self, "选择保存目录")
        if not save_dir:
            return
        
        try:
            for i, img in enumerate(self.result_images):
                path = os.path.join(save_dir, f"output_{i+1}.png")
                img.save(path, quality=95)
            
            QMessageBox.information(self, "成功", 
                f"已保存 {len(self.result_images)} 个文件到:\n{save_dir}")
        except Exception as e:
            QMessageBox.critical(self, "错误", f"保存失败: {str(e)}")


def main():
    app = QApplication(sys.argv)
    app.setStyle('Fusion')
    window = MainWindow()
    window.show()
    sys.exit(app.exec_())


if __name__ == "__main__":
    main()
