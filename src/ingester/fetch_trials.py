import time

import requests


BASE_URL = "https://clinicaltrials.gov/api/v2/studies"
# constant for 8 fields
FIELDS = ["protocolSection.identificationModule",
          "protocolSection.statusModule",
          "protocolSection.sponsorCollaboratorsModule",
          "protocolSection.descriptionModule",
          "protocolSection.conditionsModule",
          "protocolSection.designModule",
          "protocolSection.armsInterventionsModule",
          "protocolSection.eligibilityModule"]


def fetch_trials(condition, statuses, max_results=None):
    # max_results=None -> fetch every matching trial
    trials = []
    page_token = None

    while True:
        params = {
            "query.cond": condition,
            # statuses is a list (e.g. ["RECRUITING", "NOT_YET_RECRUITING"]) but API
            # wants one comma-separated string, same for fields below
            "filter.overallStatus": ",".join(statuses),
            "pageSize": min(max_results, 1000) if max_results else 1000, # api max per request
            "fields": ",".join(FIELDS),
            # "countTotal": "true",
        }
        if page_token:
            params["pageToken"] = page_token # ask for next page

        response = requests.get(BASE_URL, params=params, timeout=30)
        response.raise_for_status() # throw an error if  request failed

        data = response.json()
        trials.extend(data["studies"])
        # print(data["totalCount"]) # confirm breast cancer has 3257 trials (as of 10/6)

        page_token = data.get("nextPageToken")
        # stop when no more pages or when we have enough
        if not page_token or (max_results and len(trials) >= max_results):
            break
        time.sleep(1) # be nice to the API

    return trials[:max_results] if max_results else trials


def fetch_trial_by_id(nct_id):
    # look up one specific known trial, instead of relying on search result order
    params = {"fields": ",".join(FIELDS)}

    response = requests.get(f"{BASE_URL}/{nct_id}", params=params, timeout=30)
    response.raise_for_status()

    return response.json()  # single-trial endpoint returns the study directly, no "studies" wrapper


def fetch_version():
    # CT.gov's api version + the date its data was last refreshed (once a day), e.g.
    # {"apiVersion": "2.0.5", "dataTimestamp": "2026-10-17T09:00:05"} - used to label snapshots
    response = requests.get(BASE_URL.replace("/studies", "/version"), timeout=30)
    response.raise_for_status()
    return response.json()


if __name__ == "__main__":
    # call function once for breast cancer, recruiting + not-yet-recruiting status,
    # and store the result so we don't have to call API twice
    trials = fetch_trials("breast cancer", ["RECRUITING", "NOT_YET_RECRUITING"], max_results=10)
    # print(len(trials)==3)

    print(f"Number of trials fetched: {len(trials)}")

    first = trials[0]["protocolSection"]["identificationModule"]
    print(f"First trial: {first['nctId']} - {first['briefTitle']}")
