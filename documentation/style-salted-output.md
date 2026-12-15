# Style the Output and Write to File

You can style the output using templates and can choose to write it to a file.

There are two builtin templates for salted:
* `default.cli.jinja`: formats the output for display on the command line interface.
* `default.md.jinja`: formats the output as markdown using the [pandoc syntax](https://pandoc.org/). This can easily be converted to other formats like .docx or PDF. (See the pandoc documentation for this.)

In a terminal, the URLs in the `default.cli.jinja` report are clickable. Reports written to a file or a pipe are plain text. To turn the links off in a terminal as well, set the environment variable `NO_COLOR` (or `TERM=dumb`).

You can choose between those two templates by setting the parameter `template_name` to either of them.

For a program rather than a person to read, do not write a JSON template: set `report_format` to `json` instead. That report is always valid JSON and has a versioned schema (see [JSON report for tools and AI agents](json-report.md)).

The parameter `write_to` defaults to `cli` (command line interface). If you want to write the result to a file, set the value of `write_to` to the path of that file including the filename. Existing files will be overwritten.

The parameter `template_searchpath` defaults to `salted/templates`. This tells salted to use the builtin templates. If you want to use your own template, set this to the path **to the folder** on your file-system that has your template in it. Its name must be given with the `template_name` parameter! Do not name your template like a builtin one (`default.cli.jinja` or `default.md.jinja`): salted refuses a custom template with such a name. If you start from a copy of a builtin template, rename it, for example to `my.cli.jinja`.

Salted uses [Jinja2 templates](https://jinja.palletsprojects.com/en/2.11.x/). The name of a custom template must end in `.jinja`.

Values in a custom template are HTML-escaped, so a link text `a & b` becomes `a &amp; b`. That is right for HTML. If your template produces plain text or Markdown, wrap its content in `{% autoescape false %}` … `{% endautoescape %}`, as the builtin templates do not escape for HTML either.

The easiest start is a copy of a builtin template, as it shows the available variables. Three numbers in `statistics` are easily confused: `num_distinct` counts all distinct link targets, `num_cached` those still valid in the cache, and `num_checked` those requested in this run.


The last optional parameter is `base_url`. Assume all your HTML files will be hosted on `www.example.com`. Salted does not know that. If you set `base_url` to `https://www.example.com/` and it finds a defect link, it will tell you the defect link is in `https://www.example.com/index.html`.

If you leave `base_url` unset, salted shows paths **relative to the checked folder** (e.g. `index.html` or `blog/post.html`) instead of the full filesystem path. `base_url` is genuinely optional — do not set it to the word `None`, which is treated as unset.