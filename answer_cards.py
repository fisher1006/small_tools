#!/usr/bin/env python3
"""
答题卡制作工具
功能：从 PDF 提取题目，填充到模板图片中
方案：将 PDF 页面渲染成图片，按题目标题位置裁剪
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
    QGroupBox, QLineEdit, QGridLayout, QFrame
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
    is_partial: bool = False  # 是否为跨页的部分内容


@dataclass
class ProblemFragment:
    """题目片段（用于跨页处理）"""
    number: int
    page_num: int
    y_start: float  # 内容开始位置（标题下方）
    y_end: float    # 内容结束位置


@dataclass
class FillRegion:
    """模板中的填充区域"""
    x: int
    y: int
    width: int
    height: int
    padding: int = 20


class PDFParser:
    """PDF 解析器 - 将 PDF 渲染成图片并按题目裁剪，支持跨页"""
    
    def __init__(self, pdf_path: str, problem_prefix: str = "Problem", end_prefix: str = "Solution"):
        self.doc = fitz.open(pdf_path)
        self.problems: List[Problem] = []
        self.dpi = 250  # 渲染 DPI（提高清晰度）
        self.problem_prefix = problem_prefix.strip() if problem_prefix else ""
        self.end_prefix = end_prefix.strip() if end_prefix else ""
        self._page_images = {}  # 缓存渲染的页面图片
    
    def parse(self) -> List[Problem]:
        """解析 PDF，提取所有题目（支持跨页）"""
        self.problems = []
        
        if not self.problem_prefix:
            return self.problems
        
        # 第一步：收集所有题目标题位置
        all_problem_positions = []  # [(page_num, prob_num, y_title_start, y_title_end), ...]
        all_end_positions = []      # [(page_num, y), ...]
        
        for page_num in range(len(self.doc)):
            page = self.doc[page_num]
            
            # 找题目标题
            positions = self._find_problem_positions(page)
            for prob_num, y_start, y_end in positions:
                all_problem_positions.append((page_num, prob_num, y_start, y_end))
            
            # 找结束标记
            if self.end_prefix:
                end_positions = self._find_all_end_positions(page)
                for y in end_positions:
                    all_end_positions.append((page_num, y))
        
        if not all_problem_positions:
            return self.problems
        
        # 按页码和 y 坐标排序
        all_problem_positions.sort(key=lambda x: (x[0], x[2]))
        all_end_positions.sort(key=lambda x: (x[0], x[1]))
        
        # 第二步：确定每道题的内容范围（可能跨页）
        for i, (page_num, prob_num, y_title_start, y_title_end) in enumerate(all_problem_positions):
            page = self.doc[page_num]
            page_height = page.rect.height
            
            # 内容从标题下方开始（不包含标题）
            content_start_page = page_num
            content_start_y = y_title_end  # 从标题底部开始，不包含 "Problem X"
            
            # 默认结束位置为当前页底部
            content_end_page = page_num
            content_end_y = page_height
            
            # 查找下一个题目的位置（作为默认结束边界）
            if i + 1 < len(all_problem_positions):
                next_page, next_prob, next_y_start, _ = all_problem_positions[i + 1]
                content_end_page = next_page
                content_end_y = next_y_start
            else:
                # 最后一题，结束于最后一页底部
                content_end_page = len(self.doc) - 1
                content_end_y = self.doc[content_end_page].rect.height
            
            # 查找结束标记（在内容范围内，优先于下一题）
            for end_page, end_y in all_end_positions:
                # 结束标记必须在当前题目之后
                if end_page > content_start_page or (end_page == content_start_page and end_y > y_title_end + 10):
                    # 且在下一题之前
                    if end_page < content_end_page or (end_page == content_end_page and end_y < content_end_y):
                        content_end_page = end_page
                        content_end_y = end_y
                        break
            
            # 第三步：提取题目图片（可能需要合并多页）
            problem_img = self._extract_problem_image(
                content_start_page, content_start_y,
                content_end_page, content_end_y
            )
            
            if problem_img and problem_img.height > 20:
                self.problems.append(Problem(number=prob_num, image=problem_img))
        
        # 按题号排序
        self.problems.sort(key=lambda p: p.number)
        return self.problems
    
    def _extract_problem_image(self, start_page: int, start_y: float, 
                                end_page: int, end_y: float) -> Optional[Image.Image]:
        """
        提取题目图片，支持跨页合并
        
        核心逻辑：
        1. 从 start_y 开始裁剪到 end_y（可能跨多页）
        2. 将整个范围按内容分段（遇到空白行就分段）
        3. 每个片段去除上下空白
        4. 垂直拼接所有非空片段
        """
        scale = self.dpi / 72.0
        
        # 第一步：收集所有页面的原始裁剪区域
        raw_strips = []  # 存储每页裁剪出的原始条带
        
        for page_num in range(start_page, end_page + 1):
            page_image = self._get_page_image(page_num)
            page_height = page_image.height
            
            # 确定本页的裁剪范围
            if page_num == start_page:
                img_y_start = max(0, int(start_y * scale))
            else:
                img_y_start = 0  # 非起始页从顶部开始
            
            if page_num == end_page:
                img_y_end = min(page_height, int(end_y * scale))
            else:
                img_y_end = page_height  # 非结束页取到底
            
            if img_y_end - img_y_start < 10:
                continue
            
            # 裁剪本页的条带
            strip = page_image.crop((0, img_y_start, page_image.width, img_y_end))
            raw_strips.append(strip)
        
        if not raw_strips:
            return None
        
        # 第二步：将所有条带先拼接成一个大图
        if len(raw_strips) == 1:
            full_image = raw_strips[0]
        else:
            total_height = sum(s.height for s in raw_strips)
            max_width = max(s.width for s in raw_strips)
            full_image = Image.new("RGB", (max_width, total_height), (255, 255, 255))
            y_offset = 0
            for strip in raw_strips:
                full_image.paste(strip, (0, y_offset))
                y_offset += strip.height
        
        # 第三步：去除上下空白（不在中间分段，保持内容完整）
        result = self._trim_image_vertical(full_image)
        
        if result is None or result.height < 20:
            return None
        
        # 最后裁剪左右空白
        result = self._trim_image_sides(result)
        return result
    
    def _trim_image_vertical(self, img: Image.Image, threshold: int = 250) -> Optional[Image.Image]:
        """
        去除图片上下的空白区域，保留中间所有内容
        
        Args:
            img: 输入图片
            threshold: 判断像素是否为空白的阈值
        
        Returns:
            去除上下空白后的图片
        """
        width, height = img.size
        sample_step = max(1, width // 100)
        
        # 找顶部第一行有内容的位置
        top = 0
        for y in range(height):
            has_content = False
            for x in range(0, width, sample_step):
                pixel = img.getpixel((x, y))
                if any(c < threshold for c in pixel[:3]):
                    has_content = True
                    break
            if has_content:
                top = max(0, y - 5)  # 留一点边距
                break
        
        # 找底部最后一行有内容的位置
        bottom = height
        for y in range(height - 1, -1, -1):
            has_content = False
            for x in range(0, width, sample_step):
                pixel = img.getpixel((x, y))
                if any(c < threshold for c in pixel[:3]):
                    has_content = True
                    break
            if has_content:
                bottom = min(height, y + 5)  # 留一点边距
                break
        
        if bottom <= top:
            return None
        
        return img.crop((0, top, width, bottom))
    
    def _get_page_image(self, page_num: int) -> Image.Image:
        """获取页面图片（带缓存）"""
        if page_num not in self._page_images:
            page = self.doc[page_num]
            self._page_images[page_num] = self._render_page(page)
        return self._page_images[page_num]
    
    def _find_all_end_positions(self, page) -> List[float]:
        """找出页面中所有结束标记的 y 坐标"""
        if not self.end_prefix:
            return []
        
        blocks = page.get_text('blocks')
        positions = []
        
        for block in blocks:
            text = block[4].strip() if len(block) > 4 else ''
            if text.startswith(self.end_prefix):
                positions.append(block[1])
        
        return sorted(positions)
    
    def _find_problem_positions(self, page) -> List[Tuple[int, float, float]]:
        """找出页面中所有题目标题的位置，返回 (题号, y_start, y_end)"""
        blocks = page.get_text('blocks')
        positions = []
        
        # 动态构建正则：前缀 + 空格 + 数字
        pattern = re.compile(rf'^{re.escape(self.problem_prefix)}\s*(\d+)\s*$')
        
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
    
    def _render_page(self, page) -> Image.Image:
        """将 PDF 页面渲染成图片"""
        mat = fitz.Matrix(self.dpi / 72.0, self.dpi / 72.0)
        pix = page.get_pixmap(matrix=mat, alpha=False)
        
        img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
        return img
    
    def _trim_image_sides(self, img: Image.Image, threshold: int = 250) -> Image.Image:
        """只裁剪图片的左右空白边缘，保留底部内容"""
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
        
        if right > left:
            return img.crop((left, 0, right, height))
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
        self.setWindowTitle("答题卡制作工具")
        self.setGeometry(100, 100, 1200, 900)
        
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
        layout.setSpacing(8)
        layout.setContentsMargins(10, 10, 10, 10)
        
        # 配置区（紧凑网格布局）
        config_group = QGroupBox("配置")
        config_grid = QGridLayout(config_group)
        config_grid.setSpacing(8)
        config_grid.setContentsMargins(12, 12, 12, 12)
        
        # 第一行：PDF 文件 | 模板文件
        config_grid.addWidget(QLabel("PDF 文件:"), 0, 0)
        self.pdf_label = QLabel("未选择")
        self.pdf_label.setStyleSheet("color: gray;")
        config_grid.addWidget(self.pdf_label, 0, 1)
        pdf_btn = QPushButton("选择")
        pdf_btn.setFixedWidth(60)
        pdf_btn.clicked.connect(self._select_pdf)
        config_grid.addWidget(pdf_btn, 0, 2)
        
        config_grid.addWidget(QLabel("模板文件:"), 0, 4)
        self.template_label = QLabel("未选择")
        self.template_label.setStyleSheet("color: gray;")
        config_grid.addWidget(self.template_label, 0, 5)
        tpl_btn = QPushButton("选择")
        tpl_btn.setFixedWidth(60)
        tpl_btn.clicked.connect(self._select_template)
        config_grid.addWidget(tpl_btn, 0, 6)
        
        # 分隔
        config_grid.setColumnMinimumWidth(3, 30)
        
        # 第二行：题目前缀 | 结束前缀 | 输出前缀
        config_grid.addWidget(QLabel("题目前缀:"), 1, 0)
        self.problem_prefix_input = QLineEdit("Problem")
        self.problem_prefix_input.setMaximumWidth(150)
        self.problem_prefix_input.setToolTip("题目标题前缀，如 Problem 1")
        config_grid.addWidget(self.problem_prefix_input, 1, 1, 1, 2)
        
        config_grid.addWidget(QLabel("结束前缀:"), 1, 4)
        self.end_prefix_input = QLineEdit("Solution")
        self.end_prefix_input.setMaximumWidth(150)
        self.end_prefix_input.setToolTip("结束标记前缀，留空不使用")
        config_grid.addWidget(self.end_prefix_input, 1, 5, 1, 2)
        
        config_grid.addWidget(QLabel("输出前缀:"), 1, 8)
        self.output_prefix_input = QLineEdit("output")
        self.output_prefix_input.setMaximumWidth(150)
        self.output_prefix_input.setToolTip("输出文件名格式: 前缀_1.png")
        config_grid.addWidget(self.output_prefix_input, 1, 9)
        
        # 设置列拉伸
        config_grid.setColumnStretch(1, 1)
        config_grid.setColumnStretch(5, 1)
        config_grid.setColumnStretch(9, 1)
        
        layout.addWidget(config_group)
        
        # 操作按钮行
        btn_layout = QHBoxLayout()
        btn_layout.setSpacing(10)
        
        self.gen_btn = QPushButton("生成预览")
        self.gen_btn.clicked.connect(self._generate)
        self.gen_btn.setStyleSheet("font-weight: bold; padding: 6px 16px;")
        btn_layout.addWidget(self.gen_btn)
        
        self.save_btn = QPushButton("保存结果")
        self.save_btn.clicked.connect(self._save)
        self.save_btn.setEnabled(False)
        self.save_btn.setStyleSheet("padding: 6px 16px;")
        btn_layout.addWidget(self.save_btn)
        
        self.status_label = QLabel("")
        self.status_label.setStyleSheet("color: green; margin-left: 10px;")
        btn_layout.addWidget(self.status_label, 1)
        
        self.prev_btn = QPushButton("◀ 上一页")
        self.prev_btn.clicked.connect(self._prev_page)
        self.prev_btn.setEnabled(False)
        btn_layout.addWidget(self.prev_btn)
        
        self.page_label = QLabel("")
        self.page_label.setStyleSheet("font-weight: bold; min-width: 80px;")
        self.page_label.setAlignment(Qt.AlignCenter)
        btn_layout.addWidget(self.page_label)
        
        self.next_btn = QPushButton("下一页 ▶")
        self.next_btn.clicked.connect(self._next_page)
        self.next_btn.setEnabled(False)
        btn_layout.addWidget(self.next_btn)
        
        layout.addLayout(btn_layout)
        
        # 预览区
        preview_group = QGroupBox("预览")
        preview_layout = QVBoxLayout(preview_group)
        preview_layout.setContentsMargins(5, 5, 5, 5)
        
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
        
        problem_prefix = self.problem_prefix_input.text().strip()
        if not problem_prefix:
            QMessageBox.warning(self, "错误", "请输入题目前缀")
            return
        
        end_prefix = self.end_prefix_input.text().strip()
        
        try:
            self.status_label.setText("正在解析 PDF...")
            self.status_label.setStyleSheet("color: blue;")
            QApplication.processEvents()
            
            # 解析 PDF
            parser = PDFParser(self.pdf_path, problem_prefix, end_prefix)
            self.problems = parser.parse()
            parser.close()
            
            if not self.problems:
                QMessageBox.warning(self, "警告", 
                    f"未能从 PDF 中提取到题目\n请确保 PDF 中包含 '{problem_prefix} X' 格式的标题")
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
        
        output_prefix = self.output_prefix_input.text().strip() or "output"
        
        try:
            for i, img in enumerate(self.result_images):
                path = os.path.join(save_dir, f"{output_prefix}_{i+1}.png")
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
