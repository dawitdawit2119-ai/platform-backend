# Use AWS Lambda Python 3.12 base image
FROM public.ecr.aws/lambda/python:3.12

# Set environment variables
ENV PYTHONUNBUFFERED=1

# Install system dependencies required for WeasyPrint (GTK+ runtime libraries)
# WeasyPrint requires Cairo, Pango, GDK-PixBuf, HarfBuzz, and related libraries
RUN dnf update -y && \
    dnf install -y \
        cairo \
        cairo-gobject \
        pango \
        gdk-pixbuf2 \
        libjpeg-turbo \
        libpng \
        fontconfig \
        freetype \
        harfbuzz \
        dejavu-sans-fonts \
        libffi \
        shared-mime-info \
    && dnf clean all

# Set working directory (Lambda uses /var/task by default)
WORKDIR ${LAMBDA_TASK_ROOT}

# Copy requirements file
COPY requirements.txt .

# Install dependencies
RUN pip install --no-cache-dir -r requirements.txt

# Copy application code
COPY . .

# Set the Lambda handler
CMD ["src.main.handler"]
