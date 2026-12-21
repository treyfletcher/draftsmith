# R80 (a), negative runs: each validation rejects the value R79 and R74 forbid,
# and fails for the stated variable (expect_failures names exactly one). A run
# whose plan succeeded, or failed for another variable, fails. Keep every
# `run` at column 0: the CI `infra` job counts them.

mock_provider "aws" {}

variables {
  package_path             = "tests/fixtures/package.zip"
  execution_role_arn       = "arn:aws:iam::123456789012:role/draftsmith-demo-exec"
  origin_access_control_id = "E2OACEXAMPLE01"
}

run "rejects_reserved_concurrency_0" {
  command = plan

  variables {
    reserved_concurrency = 0
  }

  expect_failures = [var.reserved_concurrency]
}

run "rejects_reserved_concurrency_11" {
  command = plan

  variables {
    reserved_concurrency = 11
  }

  expect_failures = [var.reserved_concurrency]
}

run "rejects_read_throughput_101" {
  command = plan

  variables {
    max_read_request_units = 101
  }

  expect_failures = [var.max_read_request_units]
}

run "rejects_write_throughput_101" {
  command = plan

  variables {
    max_write_request_units = 101
  }

  expect_failures = [var.max_write_request_units]
}

run "rejects_domain_without_certificate" {
  command = plan

  variables {
    custom_domain = "draftsmith.example.com"
  }

  expect_failures = [var.custom_domain]
}

run "rejects_certificate_without_domain" {
  command = plan

  variables {
    acm_certificate_arn = "arn:aws:acm:us-east-1:123456789012:certificate/0bd1f2c3-1111-2222-3333-444455556666"
  }

  expect_failures = [var.custom_domain]
}

run "rejects_certificate_outside_us_east_1" {
  command = plan

  variables {
    custom_domain       = "draftsmith.example.com"
    acm_certificate_arn = "arn:aws:acm:eu-west-1:123456789012:certificate/0bd1f2c3-1111-2222-3333-444455556666"
  }

  expect_failures = [var.acm_certificate_arn]
}

run "accepts_the_paired_domain_and_certificate" {
  command = plan

  variables {
    custom_domain       = "draftsmith.example.com"
    acm_certificate_arn = "arn:aws:acm:us-east-1:123456789012:certificate/0bd1f2c3-1111-2222-3333-444455556666"
  }
}
