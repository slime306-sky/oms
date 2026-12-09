---
subject: Confirm you are actively working
---

# Hi {{ employee_name }},

Please confirm that you are currently active on your work session by opening the verification link below:

[Verify Active Work Session]({{ verification_url }})

Or copy and open this link:
`{{ verification_url }}`

This link expires in **{{ expires_in_minutes }} minutes**.
{% if note %}

**Note:** {{ note }}
{% endif %}
