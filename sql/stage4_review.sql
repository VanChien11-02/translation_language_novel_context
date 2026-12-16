-- Stage 4 tracks a chapter's current review and owns only linked corrections.
IF OBJECT_ID('dbo.ChapterReviewProgress','U') IS NULL
CREATE TABLE dbo.ChapterReviewProgress (
    ChapterId INT NOT NULL PRIMARY KEY REFERENCES dbo.Chapters(ChapterId),
    RunId NVARCHAR(200) COLLATE Latin1_General_100_BIN2 NOT NULL,
    RunFingerprint NVARCHAR(128) COLLATE Latin1_General_100_BIN2 NOT NULL,
    BaselineHash CHAR(64) NOT NULL,
    ReadUpto INT NULL CHECK (ReadUpto > 0),
    ReviewStatus VARCHAR(16) NOT NULL CHECK (ReviewStatus IN ('in_progress','done')),
    Revision INT NOT NULL CONSTRAINT CK_ChapterReviewProgress_Revision CHECK (Revision >= 0),
    SavedAt DATETIME2 NOT NULL DEFAULT SYSUTCDATETIME(),
    PromptSettings NVARCHAR(MAX) NULL
);
GO
IF OBJECT_ID('dbo.CK_ChapterReviewProgress_Revision','C') IS NULL
BEGIN
    DECLARE @old SYSNAME = (SELECT name FROM sys.check_constraints
        WHERE parent_object_id=OBJECT_ID('dbo.ChapterReviewProgress')
          AND parent_column_id=COLUMNPROPERTY(parent_object_id,'Revision','ColumnId'));
    IF @old IS NOT NULL
        EXEC('ALTER TABLE dbo.ChapterReviewProgress DROP CONSTRAINT ' + @old);
    ALTER TABLE dbo.ChapterReviewProgress ADD CONSTRAINT CK_ChapterReviewProgress_Revision CHECK (Revision >= 0);
END;
IF COL_LENGTH('dbo.ChapterReviewProgress','PromptSettings') IS NULL
    ALTER TABLE dbo.ChapterReviewProgress ADD PromptSettings NVARCHAR(MAX) NULL;
ELSE IF COL_LENGTH('dbo.ChapterReviewProgress','PromptSettings') <> -1
    ALTER TABLE dbo.ChapterReviewProgress ALTER COLUMN PromptSettings NVARCHAR(MAX) NULL;
GO
IF OBJECT_ID('dbo.ChapterReviewParagraphs','U') IS NULL
CREATE TABLE dbo.ChapterReviewParagraphs (
    ChapterId INT NOT NULL REFERENCES dbo.Chapters(ChapterId),
    RunFingerprint NVARCHAR(128) COLLATE Latin1_General_100_BIN2 NOT NULL,
    RunId NVARCHAR(200) COLLATE Latin1_General_100_BIN2 NOT NULL,
    BaselineHash CHAR(64) NOT NULL,
    ParagraphId BIGINT NOT NULL REFERENCES dbo.ChapterParagraphs(ParagraphId),
    ModelVersionId INT NOT NULL REFERENCES dbo.ModelVersions(ModelVersionId),
    CorrectionId BIGINT NULL REFERENCES dbo.TranslationCorrections(CorrectionId),
    Flagged BIT NOT NULL,
    PRIMARY KEY (ChapterId, RunFingerprint, RunId, BaselineHash, ParagraphId)
);
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id=OBJECT_ID('dbo.ChapterReviewParagraphs')
               AND name='UX_ChapterReviewParagraphs_Correction')
CREATE UNIQUE INDEX UX_ChapterReviewParagraphs_Correction ON dbo.ChapterReviewParagraphs(CorrectionId)
WHERE CorrectionId IS NOT NULL;
GO
