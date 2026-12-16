-- Run in the selected project database. No changes to the session's database.
IF OBJECT_ID(N'dbo.ChapterParagraphs', N'U') IS NULL
    THROW 51000, N'Chọn ContextTranslate v3 trong SSMS.', 1;
DECLARE @BookKey nvarchar(120)=N'blue-archive', @Chapter int=104;
DECLARE @BookId int=(SELECT BookId FROM dbo.Books WHERE BookKey=@BookKey);
IF @BookId IS NULL THROW 51001, N'Không tìm thấy BookKey.', 1;

SELECT DB_NAME() AS DatabaseName, BookKey, Title,
       CASE WHEN OBJECT_ID('dbo.ChapterReviewProgress','U') IS NOT NULL
             AND OBJECT_ID('dbo.ChapterReviewParagraphs','U') IS NOT NULL THEN 1 ELSE 0 END AS HasReviewTables
FROM dbo.Books WHERE BookId=@BookId;

-- One row per chapter, including chapters without paragraphs.
SELECT c.ChapterNumber, c.Title, c.ChapterStatus, COUNT(p.ParagraphId) AS Paragraphs,
       COUNT(NULLIF(LTRIM(RTRIM(p.TargetVI)),N'')) AS WithTarget,
       SUM(CASE WHEN p.IsConfirmed=1 THEN 1 ELSE 0 END) AS Confirmed
FROM dbo.Chapters c LEFT JOIN dbo.ChapterParagraphs p ON p.ChapterId=c.ChapterId AND p.BookId=c.BookId
WHERE c.BookId=@BookId
GROUP BY c.ChapterNumber,c.Title,c.ChapterStatus ORDER BY c.ChapterNumber;

SELECT j.JobId, j.JobStatus, j.ModelVersionId, m.BaseModel, j.TemplateVersion,
       j.ChunkCount, j.FailedCount, j.ImportedAt
FROM dbo.TranslationJobs j
JOIN dbo.Chapters c ON c.ChapterId=j.ChapterId AND c.BookId=j.BookId
LEFT JOIN dbo.ModelVersions m ON m.ModelVersionId=j.ModelVersionId
WHERE j.BookId=@BookId AND c.ChapterNumber=@Chapter ORDER BY j.JobId DESC;

SELECT t.ChunkIndex,t.ParaStart,t.ParaEnd,t.ModelName,t.QaFlags,t.IsReviewed,t.InputTokens,t.OutputTokens
FROM dbo.TranslationChunks t JOIN dbo.Chapters c ON c.ChapterId=t.ChapterId
WHERE c.BookId=@BookId AND c.ChapterNumber=@Chapter ORDER BY t.ChunkIndex;

SELECT Speaker, Listener, SceneState, SelfPronoun, AddressPronoun, StartPos, EndPos
FROM dbo.vw_PronounRulesNamed WHERE BookId=@BookId AND IsConfirmed=1
ORDER BY Speaker, Listener, StartPos;
