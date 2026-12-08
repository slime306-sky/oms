from os_acm.integration.permissions import add_permission

add_permission("oms.employee.create", "Create OMS employees")
add_permission("oms.employee.list", "List OMS employees")
add_permission("oms.employee.read", "Read an OMS employee")
add_permission("oms.employee.update", "Update an OMS employee")
add_permission("oms.employee.delete", "Delete an OMS employee")

add_permission("oms.department.create", "Create OMS departments")
add_permission("oms.department.list", "List own OMS departments")
add_permission("oms.department.list.all", "List all OMS departments")
add_permission("oms.department.read", "Read an OMS department")
add_permission("oms.department.update", "Update an OMS department")
add_permission("oms.department.delete", "Delete an OMS department")

add_permission("oms.category.create", "Create OMS department categories")
add_permission("oms.category.list", "List own department categories")
add_permission("oms.category.list.all", "List all department categories")
add_permission("oms.category.read", "Read an OMS department category")
add_permission("oms.category.update", "Update an OMS department category")
add_permission("oms.category.delete", "Delete an OMS department category")

add_permission("oms.family_member.create", "Create OMS employee family members")
add_permission("oms.family_member.list", "List OMS employee family members")
add_permission("oms.family_member.update", "Update OMS employee family members")
add_permission("oms.family_member.delete", "Delete OMS employee family members")

add_permission("oms.dar.create", "Create OMS DAR entries")
add_permission("oms.dar.list", "List own OMS DAR entries")
add_permission("oms.dar.list.all", "List all OMS DAR entries")
add_permission("oms.dar.read", "Read an OMS DAR entry")
add_permission("oms.dar.update", "Update an OMS DAR entry")
add_permission("oms.dar.delete", "Delete an OMS DAR entry")

add_permission("oms.customer.create", "Create OMS customers")
add_permission("oms.customer.list", "List OMS customers")
add_permission("oms.customer.read", "Read an OMS customer")
add_permission("oms.customer.update", "Update an OMS customer")
add_permission("oms.customer.delete", "Delete an OMS customer")
