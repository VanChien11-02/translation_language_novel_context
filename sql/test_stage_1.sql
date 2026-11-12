use ContextTranslate

SELECT COUNT(*) FROM dbo.ChapterParagraphs;          -- phải là 277
SELECT * FROM dbo.ChapterParagraphs;
SELECT Mode FROM dbo.ChapterParagraphs
GROUP By Mode

SELECT SceneState FROM dbo.ChapterParagraphs
GROUP By SceneState

SELECT * FROM dbo.Characters;      -- danh sách nhân vật
SELECT * FROM dbo.vw_ParagraphIssues;                -- rỗng = sạch

SELECT Name, CharacterKind, Gender, ThirdPersonPronoun, ReviewStatus FROM dbo.Characters;
SELECT SourceTerm, TargetTerm, DoNotTranslate FROM dbo.GlossaryTerms;
SELECT StyleGuide FROM dbo.Books;

SELECT ParaIndex, SourceEN FROM dbo.ChapterParagraphs WHERE ChapterNumber = 2 AND ParaIndex IN (56, 61);