# Use an official Python runtime as a base image
FROM python:3.9-slim

# Set the working directory inside the container
WORKDIR /app

# Upgrade Pip, copy requirements file and install dependencies
RUN pip install --upgrade pip
COPY requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt --progress-bar on

# Copy the application code into the container
COPY . .

# Expose the Streamlit port
EXPOSE 8502

# Command to run the app
CMD ["streamlit", "run", "app.py", "--server.port=8502", "--server.address=0.0.0.0"]
