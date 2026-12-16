-- Read-only diagnostics. Set @Chapter to NULL for the entire book.
IF OBJECT_ID(N'dbo.vw_ParagraphIssues', N'V') IS NULL
    THROW 51000, N'Chọn DB có view vw_ParagraphIssues.', 1;
DECLARE @BookKey nvarchar(120)=N'blue-archive', @Chapter int=NULL;
DECLARE @BookId int=(SELECT BookId FROM dbo.Books WHERE BookKey=@BookKey);
IF @BookId IS NULL THROW 51001, N'Không tìm thấy BookKey.', 1;

SELECT DB_NAME() AS DatabaseName, @BookKey AS BookKey, p.IsConfirmed, p.Mode, COUNT_BIG(*) AS Paragraphs
FROM dbo.ChapterParagraphs p
WHERE p.BookId=@BookId AND (@Chapter IS NULL OR p.ChapterNumber=@Chapter)
GROUP BY p.IsConfirmed,p.Mode ORDER BY p.IsConfirmed DESC,p.Mode;

-- A missing speaker may be expected for unlabeled training. Always inspect gaps and mismatches.
SELECT i.Issue, p.IsConfirmed, COUNT_BIG(*) AS Occurrences,
       MIN(i.ChapterNumber) AS FirstChapter, MAX(i.ChapterNumber) AS LastChapter
FROM dbo.vw_ParagraphIssues i LEFT JOIN dbo.ChapterParagraphs p
    ON p.BookId=i.BookId AND p.ChapterNumber=i.ChapterNumber AND p.ParaIndex=i.ParaIndex
WHERE i.BookId=@BookId AND (@Chapter IS NULL OR i.ChapterNumber=@Chapter)
GROUP BY i.Issue,p.IsConfirmed ORDER BY i.Issue,p.IsConfirmed DESC;

IF @Chapter IS NOT NULL
    SELECT ChapterNumber,ParaIndex,Issue FROM dbo.vw_ParagraphIssues
    WHERE BookId=@BookId AND ChapterNumber=@Chapter ORDER BY ParaIndex,Issue;
