import unittest

from tex_packages import extract, extract_submission


class PackageExtractionTest(unittest.TestCase):
    def test_literal_declarations_and_comments(self):
        source = r"""
        \documentclass[
          key={closing bracket ] inside a group}
        ]{article}
        % \usepackage{commented}
        \RequirePackage{amsmath.sty}
        \usepackage[demo] % comment between arguments
        {am%
          smath, graphicx,}
        \usepackage{graphicx}
        \usepackage{\selectedPackage}
        \input{packages}
        \begin{document}
        \usepackage{afterpreamble}
        \input{body}
        \end{document}
        """
        result = extract(source, "resolved")
        self.assertEqual(result.status, "eligible")
        self.assertEqual(result.document_class, "article")
        self.assertEqual(result.packages, {"amsmath", "graphicx"})
        self.assertEqual(result.unresolved_names, 1)
        self.assertEqual(result.preamble_input_count, 1)

    def test_escaped_percent_and_inactive_code(self):
        source = r"""
        \documentclass{article}
        \% \usepackage{visible}
        \\% \usepackage{commented}
        \newcommand{\example}{\usepackage{insideMacro}}
        \iffalse
          \iftrue\usepackage{inactive}\fi
        \else
          \usepackage{active}
        \fi
        \verb|\usepackage{inlineExample}|
        \begin{verbatim}
        \begin{document}\usepackage{verbatimExample}
        \end{verbatim}
        \begin{document}
        Body.
        \end{document}
        """
        result = extract(source, "single")
        self.assertEqual(result.packages, {"active", "visible"})
        self.assertEqual(result.nested_declarations, 1)

    def test_excluded_sources(self):
        wrapper = r"""
        \documentclass{article}
        \usepackage{pdfpages}
        \begin{document}
        % Wrapper only
        \includepdf[pages=-]{paper.pdf}
        \end{document}
        """
        self.assertEqual(extract(wrapper, "single").status, "pdf_wrapper")
        self.assertEqual(extract(wrapper, "single").packages, set())
        self.assertEqual(extract(wrapper, "fallback").status, "unresolved_main_file")
        self.assertEqual(extract("%auto-ignore\n", "single").status, "withdrawal_stub")
        self.assertEqual(extract(r"\input plain \bye", "single").status, "no_document_boundary")
        ordinary_paper = wrapper.replace("% Wrapper only", "Our abstract")
        self.assertEqual(extract(ordinary_paper, "single").packages, {"pdfpages"})

    def test_eligible_paper_without_declarations(self):
        source = r"\documentstyle{article} \begin{document} Body. \end{document}"
        result = extract(source, "single")
        self.assertEqual(result.status, "eligible")
        self.assertEqual(result.packages, set())

    def test_local_inputs_are_expanded_in_preamble_order(self):
        files = {
            "main.tex": br"""
                \documentclass{article}
                \input preamble/packages
                \include{appendix-packages}
                \begin{document}
                \input{body}
                \end{document}
            """,
            "preamble/packages.tex": br"""
                \RequirePackage{amsmath,graphicx}
                \input{nested}
                \input{../outside}
                \input{\dynamic_file}
            """,
            "preamble/nested.tex": br"""
                \input{preamble/packages}
                \usepackage{color}
                \endinput
                \usepackage{afterEndinput}
            """,
            "appendix-packages.tex": br"\usepackage{booktabs,graphicx}",
            "body.tex": br"\usepackage{body}",
        }
        result = extract_submission(files)
        self.assertEqual(result.status, "eligible")
        self.assertEqual(result.main_file, "main.tex")
        self.assertEqual(result.packages, {"amsmath", "graphicx", "color", "booktabs"})
        self.assertEqual(result.unresolved_inputs, 3)

    def test_document_start_in_include_ends_parent_preamble(self):
        files = {
            "main.tex": br"\documentclass{article}\input{start}\usepackage{tooLate}",
            "start.tex": br"\usepackage{array}\begin{document}Text.\end{document}",
        }
        result = extract_submission(files)
        self.assertEqual(result.status, "eligible")
        self.assertEqual(result.packages, {"array"})

    def test_main_file_selection(self):
        source = br"\documentclass{article}\usepackage{%s}\begin{document}Text.\end{document}"
        files = {
            "a.tex": source % b"color",
            "b.tex": source % b"graphicx",
            "anc/main.tex": source % b"fancybox",
        }
        self.assertEqual(extract_submission(files).status, "unresolved_main_file")
        self.assertEqual(extract_submission(files, main_file="b.tex").packages, {"graphicx"})
        files["b.tex"] = files["a.tex"]
        self.assertEqual(extract_submission(files).packages, {"color"})


if __name__ == "__main__":
    unittest.main()
