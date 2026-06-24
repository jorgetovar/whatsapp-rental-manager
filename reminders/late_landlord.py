from agent.reminders import job_late_landlord_alert


def lambda_handler(event, context):
    job_late_landlord_alert()
    return {"statusCode": 200}
