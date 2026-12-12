"""GraphQL operation documents for Octopus Energy Spain.

These are private Kraken GraphQL operations observed in the Octopus Spain web
application and validated against the direct Kraken endpoint when possible.
Keep operation documents here so the API client remains focused on domain
methods and response mapping.
"""

from __future__ import annotations

AUTH_MUTATION = """
mutation obtainKrakenToken($input: ObtainJSONWebTokenInput!) {
  obtainKrakenToken(input: $input) {
    token
    refreshToken
    refreshExpiresIn
  }
}
"""

VIEWER_SUPPLIES_QUERY = """
query ViewerSupplies {
  viewer {
    accounts {
      ... on Account {
        number
        ledgers {
          ledgerType
          number
        }
        properties {
          id
          electricitySupplyPoints {
            activeAgreement {
              id
            }
          }
        }
      }
    }
  }
}
"""

LEDGER_AGREEMENTS_QUERY = """
query LedgerAgreements($accountNumber: String!) {
  account(accountNumber: $accountNumber) {
    ledgers {
      number
      ledgerType
      agreements(first: 100) {
        edges {
          node { id }
        }
      }
    }
  }
}
"""

VIEWER_ACCOUNT_QUERY = """
query ViewerAccount {
  viewer {
    accounts {
      ... on Account {
        number
        createdAt
        accountType
        ledgers {
          ledgerType
          balance
          number
        }
      }
    }
  }
}
"""

VIEWER_SAFE_QUERY = """
query Viewer {
  viewer {
    preferences {
      isOptedInToOfferMessages
    }
    accounts {
      ... on Account {
        createdAt
        accountType
        properties {
          id
          electricitySupplyPoints {
            status
            selfConsumptionCode
          }
          gasSupplyPoints {
            status
          }
        }
      }
    }
  }
}
"""

VIEWER_PROPERTY_QUERY = """
query ViewerProperty {
  viewer {
    accounts {
      ... on Account {
        number
        properties {
          id
          electricitySupplyPoints {
            status
            activeAgreement {
              id
              product {
                code
                atr
              }
            }
          }
          gasSupplyPoints {
            status
            activeAgreement {
              id
              product {
                code
              }
            }
          }
        }
      }
    }
  }
}
"""

AGREEMENT_QUERY = """
query Agreement($id: ID!) {
  agreement(id: $id) {
    id
    validFrom
    validTo
    product {
      displayName
      code
      prices(decimalPlaces: 6, powerDecimalPlaces: 6) {
        fixedTerm
        variableTerm
        fixedTermWithTaxes
        variableTermWithTaxes
        fixedTermUnits
        variableTermUnits
        surplusRate
      }
      params
    }
  }
}
"""

BILLING_INFO_QUERY = """
query BillingInfo($accountNumber: String!, $ledgerNumber: String!) {
  accountBillingInfo(accountNumber: $accountNumber) {
    ledgers(ledgerNumber: $ledgerNumber) {
      ledgerType
      balance
      statementsWithDetails(first: 1) {
        edges {
          node {
            amount
            consumptionStartDate
            consumptionEndDate
            issuedDate
          }
        }
      }
    }
  }
}
"""

BILLS_QUERY = """
query Bills($accountNumber: String!, $ledgerNumber: String!, $first: Int!, $after: String) {
  account(accountNumber: $accountNumber) {
    ledgers(ledgerNumber: $ledgerNumber) {
      invoices(first: $first, after: $after, orderBy: FINALIZED_AT_DESC) {
        edges {
          node {
            id
            number
            consumptionStartDate: earliestChargeAt
            consumptionEndDate: latestChargeAt
            invoicedAmount
            issuedDate: firstIssued
            isHeld
            annulledBy {
              id
            }
          }
        }
        pageInfo {
          hasNextPage
        }
      }
    }
  }
}
"""

BILL_QUERY = """
query Bill($accountNumber: String!, $ledgerNumber: String!, $statementId: Int!, $after: String) {
  account(accountNumber: $accountNumber) {
    ledgers(ledgerNumber: $ledgerNumber) {
      statements(first: 1, after: $after, statementId: $statementId) {
        edges {
          node {
            id
            pdfUrl
          }
        }
      }
      invoices(first: 1, after: $after, invoiceId: $statementId) {
        edges {
          node {
            id
            pdfUrl
          }
        }
      }
    }
  }
}
"""

CREDITS_QUERY = """
query AccountCreditsQuery($accountNumber: String!, $ledgerNumber: String, $fromDate: Date!, $after: String) {
  account(accountNumber: $accountNumber) {
    ledgers(ledgerNumber: $ledgerNumber) {
      transactions(fromDate: $fromDate, first: 100, after: $after) {
        pageInfo {
          hasNextPage
          endCursor
        }
        edges {
          node {
            __typename
            ... on Credit {
              amounts {
                gross
              }
              createdAt
              reasonCode
            }
          }
        }
      }
    }
  }
}
"""

LINKED_SUPPLY_SAFE_QUERY = """
query LinkedSupplyPointAccounts {
  viewer {
    accounts {
      ... on Account {
        properties {
          electricitySupplyPoints {
            id
          }
          gasSupplyPoints {
            id
          }
        }
      }
    }
  }
}
"""

REFERRALS_SAFE_QUERY = """
query AccountReferrals($accountNumber: String!, $before: String, $after: String, $first: Int, $status: ReferralStatus) {
  account(accountNumber: $accountNumber) {
    referrals(before: $before, after: $after, first: $first, status: $status) {
      edgeCount
      pageInfo {
        hasNextPage
        hasPreviousPage
        startCursor
        endCursor
      }
      totalCount
    }
    activeReferralSchemes {
      domestic {
        referralUrl
      }
    }
  }
}
"""

DEVICES_QUERY = """
query getDevices($accountNumber: String!) {
  devices(accountNumber: $accountNumber) {
    deviceType
    status {
      current
    }
  }
}
"""

SOLAR_WALLET_QUERY = """
query SolarWallet($accountNumber: String!) {
  account(accountNumber: $accountNumber) {
    ledgers {
      ledgerType
      balance
      creditTransferPermissionsData {
        toTargetLedgers {
          ledgerNumber
          accountNumber
          validFrom
          validTo
        }
      }
    }
  }
}
"""

KRAKENFLEX_QUERY = """
query KrakenFlex($accountNumber: String!, $propertyId: Int, $propertyIdString: ID) {
  eligibleDeviceTypes(accountNumber: $accountNumber, propertyId: $propertyId)
  devices(accountNumber: $accountNumber, propertyId: $propertyIdString) {
    __typename
    id
    name
    deviceType
    provider
    propertyId
    status {
      __typename
      current
      isSuspended
      currentState
    }
  }
}
"""

KRAKENFLEX_DISPATCHES_QUERY = """
query KrakenFlexDispatches($deviceId: String!) {
  flexPlannedDispatches(deviceId: $deviceId) {
    start
    end
    type
    energyAddedKwh
  }
}
"""

MEASUREMENTS_QUERY = """
query getAccountMeasurements(
  $propertyId: ID!
  $first: Int!
  $after: String
  $utilityFilters: [UtilityFiltersInput!]
  $includeCosts: Boolean!
  $startAt: DateTime
  $endAt: DateTime
  $timezone: String
) {
  property(id: $propertyId) {
    measurements(
      first: $first
      after: $after
      utilityFilters: $utilityFilters
      startAt: $startAt
      endAt: $endAt
      timezone: $timezone
    ) {
      pageInfo {
        hasNextPage
        endCursor
      }
      totalCount
      edges {
        node {
          value
          unit
          ... on IntervalMeasurementType {
            startAt
            endAt
          }
          metaData @include(if: $includeCosts) {
            statistics {
              type
              costExclTax {
                costCurrency
                estimatedAmount
              }
              costInclTax {
                costCurrency
                estimatedAmount
              }
            }
          }
        }
      }
    }
  }
}
"""
