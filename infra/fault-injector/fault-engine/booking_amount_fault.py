import requests
import time
import logging

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

def inject_booking_amount_field_mismatch_fault(
    fault_service_url: str = "http://localhost:8010",
    fault_name: str = "BOOKING_AMOUNT_FIELD_MISMATCH",
    duration_minutes: int = 5
):
    set_url = f"{fault_service_url}/app-fault/{fault_name}/set"
    reset_url = f"{fault_service_url}/app-fault/{fault_name}/reset"
    try:
        logger.info(f"Setting fault flag: {fault_name}")
        set_response = requests.put(set_url, timeout=30)
        if set_response.status_code != 200:
            return {"status": "error", "message": f"Failed to set fault: {set_response.text}"}
        duration_seconds = duration_minutes * 60
        logger.info(f"Keeping fault active for {duration_seconds} seconds")
        time.sleep(duration_seconds)
        reset_response = requests.put(reset_url, timeout=30)
        if reset_response.status_code == 200:
            return {"status": "completed", "fault_name": fault_name}
        return {"status": "error", "message": f"Failed to reset fault: {reset_response.text}"}
    except Exception as e:
        return {"status": "error", "message": str(e)}

def reset_booking_amount_field_mismatch_fault(
    fault_service_url: str = "http://localhost:8010",
    fault_name: str = "BOOKING_AMOUNT_FIELD_MISMATCH"
):
    reset_url = f"{fault_service_url}/app-fault/{fault_name}/reset"
    try:
        response = requests.put(reset_url, timeout=30)
        if response.status_code == 200:
            return {"status": "success"}
        return {"status": "error", "message": response.text}
    except Exception as e:
        return {"status": "error", "message": str(e)}

if __name__ == "__main__":
    print(inject_booking_amount_field_mismatch_fault())
