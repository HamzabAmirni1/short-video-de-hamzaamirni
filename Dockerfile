# Use an official Python runtime as a parent image
FROM python:3.12-slim-bookworm

# Install system dependencies for MoviePy, fonts, and C++ build tools
RUN apt-get update && apt-get install -y \
    ffmpeg \
    imagemagick \
    fonts-noto-cjk \
    fonts-noto-color-emoji \
    fonts-liberation \
    git \
    cmake \
    build-essential \
    firefox-esr \
    wget \
    curl \
    gnupg \
    && wget -q -O - https://dl-ssl.google.com/linux/linux_signing_key.pub | apt-key add - \
    && echo "deb [arch=amd64] http://dl.google.com/linux/chrome/deb/ stable main" >> /etc/apt/sources.list.d/google.list \
    && apt-get update && apt-get install -y google-chrome-stable \
    && pip install playwright \
    && playwright install-deps \
    && rm -rf /var/lib/apt/lists/*

# Install Geckodriver
RUN GECKODRIVER_VERSION=$(wget -qO- "https://api.github.com/repos/mozilla/geckodriver/releases/latest" | grep '"tag_name":' | sed -E 's/.*"([^"]+)".*/\1/') \
    && wget https://github.com/mozilla/geckodriver/releases/download/$GECKODRIVER_VERSION/geckodriver-$GECKODRIVER_VERSION-linux64.tar.gz \
    && tar -xvzf geckodriver-$GECKODRIVER_VERSION-linux64.tar.gz \
    && chmod +x geckodriver \
    && mv geckodriver /usr/local/bin/ \
    && rm geckodriver-$GECKODRIVER_VERSION-linux64.tar.gz

# Fix ImageMagick policy to allow text processing
# Fix ImageMagick policy to allow text processing (try both IM6 and IM7 paths)
RUN if [ -f /etc/ImageMagick-6/policy.xml ]; then \
      sed -i 's/rights="none" pattern="@\*/rights="read|write" pattern="@*"/g' /etc/ImageMagick-6/policy.xml; \
    fi

# Set the working directory
WORKDIR /app

# Copy requirements and install
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy all files
COPY . .

# Create config.json from example if not uploaded
RUN if [ ! -f config.json ]; then cp config.example.json config.json; fi

# Ensure .mp directory exists
RUN mkdir -p .mp

# Expose port 7860 (Hugging Face default)
EXPOSE 7860

# Command to run the app with threaded workers and long timeout for video generation
CMD ["gunicorn", "--bind", "0.0.0.0:7860", "--workers", "1", "--threads", "2", "--timeout", "0", "app:app"]
