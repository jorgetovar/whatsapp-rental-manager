from agent.reminders import job_anniversary_check


def lambda_handler(event, context):
    job_anniversary_check()
    return {"statusCode": 200}
