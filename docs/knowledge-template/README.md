# Team knowledge templates

Copy the files you want into `.infra-reviewer/knowledge/` in the repository you review, then edit them.
Every `.md` file in that folder is given to the `standards` AI reviewer, and only to it.

Tips:

- Write rules a reviewer can check by reading one file: "every `aws_s3_bucket` has an `owner` tag",
  not "follow good practice".
- Give a short example of right and wrong for each rule.
- Say how severe a broken rule is. Without that, the reviewer reports it as `low` or `medium`.
- Keep the whole folder under 30,000 characters. Delete rules that no longer apply.
- Do not put secrets, hostnames or account numbers here: the text is sent to your AI provider.
