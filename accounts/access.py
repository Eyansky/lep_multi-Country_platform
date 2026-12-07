OPERATOR_PERMISSION = "accounts.provision_platform"


def is_operator(user):
    return user.is_staff and user.has_perm(OPERATOR_PERMISSION)
