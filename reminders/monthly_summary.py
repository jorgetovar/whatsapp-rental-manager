from agent.reminders import job_monthly_summary


def lambda_handler(event, context):
    job_monthly_summary()
    return {"statusCode": 200}
