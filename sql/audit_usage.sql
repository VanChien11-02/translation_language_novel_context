-- Read-only. Choose the project database in SSMS. Counts disclose no source text.
SET NOCOUNT ON;
IF OBJECT_ID(N'dbo.ChapterParagraphs', N'U') IS NULL
    THROW 51000, N'Chọn DB có schema ContextTranslate v3 trước khi kiểm kê.', 1;

SELECT DB_NAME() AS DatabaseName, t.name AS TableName, COUNT_BIG(*) AS ColumnCount,
       MAX(p.RowCountEstimate) AS RowCountEstimate,
       (SELECT COUNT(*) FROM sys.foreign_keys f WHERE f.referenced_object_id=t.object_id) AS IncomingFKs
FROM sys.tables t
JOIN sys.columns c ON c.object_id=t.object_id
JOIN (SELECT object_id, SUM(rows) AS RowCountEstimate FROM sys.partitions
      WHERE index_id IN (0,1) GROUP BY object_id) p ON p.object_id=t.object_id
WHERE t.schema_id=SCHEMA_ID(N'dbo')
GROUP BY t.object_id,t.name
ORDER BY RowCountEstimate DESC, t.name;

-- Optional exact profile of nullable columns. One aggregate per table.
-- Empty tables and columns with no values are different cases.
DECLARE @table sysname, @id int, @counts nvarchar(max), @values nvarchar(max), @sql nvarchar(max)=N'';
DECLARE tables_to_profile CURSOR LOCAL FAST_FORWARD FOR
    SELECT t.object_id,t.name FROM sys.tables t
    WHERE t.schema_id=SCHEMA_ID(N'dbo') AND EXISTS (
        SELECT 1 FROM sys.columns c WHERE c.object_id=t.object_id AND c.is_nullable=1);
OPEN tables_to_profile;
FETCH NEXT FROM tables_to_profile INTO @id,@table;
WHILE @@FETCH_STATUS=0
BEGIN
    SELECT @counts=(SELECT N', COUNT_BIG(CASE WHEN '+QUOTENAME(name)+N' IS NOT NULL THEN 1 END) AS n'
                          +CONVERT(nvarchar(10),column_id)
                    FROM sys.columns WHERE object_id=@id AND is_nullable=1
                    ORDER BY column_id FOR XML PATH(''),TYPE).value('.','nvarchar(max)');
    SELECT @values=STUFF((SELECT N',(N'+QUOTENAME(name,'''')+N', a.n'+CONVERT(nvarchar(10),column_id)+N')'
                         FROM sys.columns WHERE object_id=@id AND is_nullable=1
                         ORDER BY column_id FOR XML PATH(''),TYPE).value('.','nvarchar(max)'),1,1,N'');
    SET @sql += CASE WHEN @sql=N'' THEN N'' ELSE N' UNION ALL ' END
        +N'SELECT N'+QUOTENAME(@table,'''')+N' AS TableName, v.ColumnName, a.TotalRows, v.Populated
           FROM (SELECT COUNT_BIG(*) AS TotalRows'+@counts+N' FROM dbo.'+QUOTENAME(@table)+N') a
           CROSS APPLY (VALUES '+@values+N') v(ColumnName, Populated)';
    FETCH NEXT FROM tables_to_profile INTO @id,@table;
END;
CLOSE tables_to_profile;
DEALLOCATE tables_to_profile;
IF @sql<>N''
BEGIN
    SET @sql += N' ORDER BY TableName, ColumnName';
    EXEC sys.sp_executesql @sql;
END;
