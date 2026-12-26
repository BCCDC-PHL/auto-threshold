import csv
import datetime
import json
import logging
import uuid

import requests
from requests.auth import HTTPBasicAuth

from jinja2 import BaseLoader, Environment
from importlib.resources import files

from auto_threshold.model import Analysis

# Without a timeout, an unresponsive server would block all analyses.
REQUEST_TIMEOUT_SECONDS = 30


def _get_access_token(email_config: dict):
    """
    Get an access token from the MCMS auth service.

    :param config: A dict containing the MCMS auth service URL, client ID, and client secret.
                   Required keys are: ['auth_url', 'client_id', 'client_secret'].
    :type config: dict
    :return: A dict containing the access token and other info.
             Keys are: ['access_token', 'token_type', 'expires_in', 'timestamp_token_received'].
    :rtype: dict
    """
    auth_url = email_config['auth_url']
    client_id = email_config['client_id']
    client_secret = email_config['client_secret']

    auth = HTTPBasicAuth(client_id, client_secret)
    headers = {
        "Accept": "application/json",
        "Content-Type": "application/x-www-form-urlencoded",
    }
    data = {
        "client_id": client_id,
        "grant_type": "client_credentials",
    }
    response = requests.post(auth_url, data=data, headers=headers, auth=auth, timeout=REQUEST_TIMEOUT_SECONDS)
    response_json = {}
    if response.status_code == 200:
        response_json = response.json()
        timestamp = datetime.datetime.now().isoformat()
        response_json['timestamp_token_received'] = timestamp
    else:
        logging.error({
            'event_type': 'email_authentication_failed',
            'status_code': response.status_code,
            'message': response.text
        })
        return None

    access_token = response_json['access_token']

    return access_token


def _prepare_email_body(email_data: dict, notification_config: dict):
    """
    """
    message_id = str(uuid.uuid4())
    sender_email = notification_config['sender_email']
    recipients = notification_config['recipient_email_addresses']
    sequencing_run_id = email_data['sequencing_run_id']
    subject_tag = notification_config.get('subject_tag', "auto-threshold")
    subject = f"[{subject_tag}] Analysis Complete: {sequencing_run_id}"

    template_path = files("auto_threshold.templates").joinpath("analysis_complete_email.html")
    
    template_text = template_path.read_text()

    env = Environment(loader=BaseLoader(), autoescape=True)
    template = env.from_string(template_text)

    body = template.render(email_data)
    
    email_request_body = {
        "messageId": message_id,
        "from": sender_email,
        "email": {
            "to": recipients,
            "subject": subject,
            "bodyType": "html",
            "body": body,
        }
    }

    return email_request_body


def _collect_email_data(analysis: Analysis) -> dict:
    """
    Collect the results of each library from threshold's `sample_summary.csv`.

    :param analysis: A completed analysis
    :type analysis: Analysis
    :return: Data to be included in the email
    :rtype: dict
    """
    with open(analysis.outdir / 'summary' / 'sample_summary.csv', 'r', newline='') as f:
        libraries = [{
            'library_id': row['sample'],
            'project_id': row['project_id'],
            'species': row['sylph_top_species_name'],
            'species_check': row['sylph_verdict'],
            'assembly_qc': row['speccheck_overall_qc'],
        } for row in csv.DictReader(f)]

    return {
        'sequencing_run_id': analysis.sequencing_run.sequencing_run_id,
        'libraries': sorted(libraries, key=lambda library: library['library_id']),
    }


def send_notification_email(analysis: Analysis, notification_config: dict):
    """
    Send an email with a summary of a completed analysis.
    """
    access_token = _get_access_token(notification_config)
    if not access_token:
        return None

    email_data = _collect_email_data(analysis)
    email_body = _prepare_email_body(email_data, notification_config)
    email_url = notification_config['email_url']
    headers = {
        "Accept": "application/json",
        "Content-Type": "application/json",
        "Authorization": "Bearer " + access_token,
    }

    response = requests.post(email_url, data=json.dumps(email_body), headers=headers, timeout=REQUEST_TIMEOUT_SECONDS)
    if not response.ok:
        logging.error({
            'event_type': 'send_notification_email_failed',
            'status_code': response.status_code,
            'message': response.text
        })

    return None

