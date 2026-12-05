import os
from docx import Document
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas
from reportlab.platypus import SimpleDocTemplate, Paragraph
from reportlab.lib.styles import getSampleStyleSheet
from io import BytesIO
import zipfile

def get_file_extension(filename):
    """Extract file extension from filename"""
    return filename.split('.')[-1].lower() if '.' in filename else ''

def convert_file_if_needed(file_bytes, filename, target_format):
    """Convert file to target format if needed"""
    source_ext = get_file_extension(filename)
    base_name = os.path.splitext(filename)[0]
    
    if source_ext == target_format:
        return file_bytes, filename
    
    # Conversion: DOCX → PDF
    if source_ext == 'docx' and target_format == 'pdf':
        return docx_to_pdf(file_bytes, f"{base_name}.pdf")
    
    # Conversion: Images → PDF
    if source_ext in ['jpg', 'jpeg', 'png', 'gif'] and target_format == 'pdf':
        return image_to_pdf(file_bytes, f"{base_name}.pdf")
    
    raise ValueError(f"Conversion from {source_ext} to {target_format} is not supported")

def docx_to_pdf(docx_bytes, output_filename):
    """Convert DOCX to PDF"""
    doc = Document(BytesIO(docx_bytes))
    
    pdf_buffer = BytesIO()
    pdf = SimpleDocTemplate(pdf_buffer, pagesize=letter)
    styles = getSampleStyleSheet()
    story = []
    
    for para in doc.paragraphs:
        if para.text.strip():
            story.append(Paragraph(para.text, styles['Normal']))
    
    pdf.build(story)
    pdf_buffer.seek(0)
    
    return pdf_buffer.getvalue(), output_filename

def image_to_pdf(image_bytes, output_filename):
    """Convert image to PDF"""
    from reportlab.lib.utils import ImageReader
    from PIL import Image
    
    image = Image.open(BytesIO(image_bytes))
    
    pdf_buffer = BytesIO()
    c = canvas.Canvas(pdf_buffer, pagesize=letter)
    
    img_width, img_height = image.size
    page_width, page_height = letter
    
    max_width = page_width - 72
    max_height = page_height - 72
    
    scale = min(max_width / img_width, max_height / img_height)
    new_width = img_width * scale
    new_height = img_height * scale
    
    x = (page_width - new_width) / 2
    y = (page_height - new_height) / 2
    
    c.drawImage(ImageReader(BytesIO(image_bytes)), x, y, width=new_width, height=new_height)
    c.save()
    
    pdf_buffer.seek(0)
    return pdf_buffer.getvalue(), output_filename
