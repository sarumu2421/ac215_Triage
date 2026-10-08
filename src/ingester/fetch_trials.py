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


def fetch_trials(condition, statuses, max_results=10):
    params = {
        "query.cond": condition,
        # statuses is a list (e.g. ["RECRUITING", "NOT_YET_RECRUITING"]) but API
        # wants one comma-separated string, same for fields below
        "filter.overallStatus": ",".join(statuses),
        "pageSize": max_results,
        "fields": ",".join(FIELDS),
        "countTotal": "true",
    }

    response = requests.get(BASE_URL, params=params)
    response.raise_for_status() # throw an error if  request failed

    data = response.json()
    # print(data["totalCount"]) # confirm breast cancer has 3257 trials (as of 10/6)
    return data["studies"] # list of trials lives under this key


def fetch_trial_by_id(nct_id):
    # look up one specific known trial, instead of relying on search result order
    params = {"fields": ",".join(FIELDS)}

    response = requests.get(f"{BASE_URL}/{nct_id}", params=params)
    response.raise_for_status()

    return response.json()  # single-trial endpoint returns the study directly, no "studies" wrapper


if __name__ == "__main__":
    # call function once for breast cancer, recruiting + not-yet-recruiting status,
    # and store the result so we don't have to call API twice
    trials = fetch_trials("breast cancer", ["RECRUITING", "NOT_YET_RECRUITING"], max_results=10)
    # print(len(trials)==3)

    print(f"Number of trials fetched: {len(trials)}")

    first = trials[0]["protocolSection"]["identificationModule"]
    print(f"First trial: {first['nctId']} - {first['briefTitle']}")
