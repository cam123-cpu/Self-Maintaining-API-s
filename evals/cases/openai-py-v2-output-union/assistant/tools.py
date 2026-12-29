from openai import OpenAI

client = OpenAI()


def last_output(conversation_id):
    item = client.conversations.last_tool_output(conversation_id)
    return item.output.strip()


class Job:
    output = "done"


def job_output():
    job = Job()
    return job.output.strip()
