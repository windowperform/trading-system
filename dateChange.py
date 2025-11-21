import json
from datetime import datetime

# File path
file_path = "static/data/sample_data.json"

def update_datetime_format_in_file(file_path):
    try:
        # Step 1: Read JSON data
        with open(file_path, "r") as f:
            data = json.load(f)

        # Ensure it's a list (for single object, wrap in list)
        if isinstance(data, dict):
            data = [data]

        # Step 2: Convert date format for each record
        for item in data:
            if "datetime" in item:
                try:
                    dt = datetime.strptime(item["datetime"], "%d-%b-%Y %H:%M")
                    item["datetime"] = dt.strftime("%Y-%m-%d %H:%M")
                except ValueError:
                    pass  # Skip invalid formats safely

        # Step 3: Write back to JSON file
        with open(file_path, "w") as f:
            json.dump(data, f, indent=2)

        print(f"✅ Date format updated successfully in {file_path}")

    except Exception as e:
        print(f"❌ Error updating datetime format: {e}")

# Run the function
update_datetime_format_in_file(file_path)
