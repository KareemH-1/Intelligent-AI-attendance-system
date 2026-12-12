USE IntelligentAttendanceDB;
GO

IF OBJECT_ID('dbo.CK_StudentAttendance_Status', 'C') IS NOT NULL
BEGIN
    ALTER TABLE dbo.StudentAttendance
    DROP CONSTRAINT CK_StudentAttendance_Status;
END;
GO

IF COL_LENGTH('dbo.StudentAttendance', 'recorded_at') IS NULL
BEGIN
    ALTER TABLE dbo.StudentAttendance
    ADD recorded_at DATETIME2 NULL;
END;
GO

IF COL_LENGTH('dbo.StudentAttendance', 'recorded_at') IS NOT NULL
BEGIN
    EXEC(N'
        UPDATE dbo.StudentAttendance
        SET recorded_at = COALESCE(check_in_time, SYSDATETIME())
        WHERE recorded_at IS NULL;
    ');

    EXEC(N'
        ALTER TABLE dbo.StudentAttendance
        ALTER COLUMN recorded_at DATETIME2 NOT NULL;
    ');
END;
GO

IF OBJECT_ID('dbo.DF_StudentAttendance_recorded_at', 'D') IS NULL
BEGIN
    ALTER TABLE dbo.StudentAttendance
    ADD CONSTRAINT DF_StudentAttendance_recorded_at
        DEFAULT SYSDATETIME() FOR recorded_at;
END;
GO

ALTER TABLE dbo.StudentAttendance
ALTER COLUMN check_in_time DATETIME2 NULL;
GO

ALTER TABLE dbo.StudentAttendance
ADD CONSTRAINT CK_StudentAttendance_Status
    CHECK (attendance_status IN ('Present', 'Late', 'Absent'));
GO
