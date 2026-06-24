from agent.reminders import job_annual_report


def lambda_handler(event, context):
    job_annual_report()
    return {"statusCode": 200}
