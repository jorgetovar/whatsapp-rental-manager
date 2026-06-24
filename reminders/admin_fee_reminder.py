from agent.reminders import job_admin_fee_reminder


def lambda_handler(event, context):
    job_admin_fee_reminder()
    return {"statusCode": 200}
