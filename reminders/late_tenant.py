from agent.reminders import job_late_tenant_reminder


def lambda_handler(event, context):
    job_late_tenant_reminder()
    return {"statusCode": 200}
