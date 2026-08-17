FROM python:3.12-slim

WORKDIR /app

# Install system dependencies if any are needed for Python packages
# RUN apt-get update && apt-get install -y --no-install-recommends gcc && rm -rf /var/lib/apt/lists/*

# Copy requirements first to leverage Docker cache
COPY requirements.txt .

RUN pip install --no-cache-dir -r requirements.txt

# Copy the rest of the application
COPY . .

# Expose port 3026
EXPOSE 3026

# Command to run the application
# CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "3009"]
CMD ["python", "run.py"]