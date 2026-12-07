import mysql.connector
def get_connection():
    conn = mysql.connector.connect(
        host="127.0.0.1",
        port=3306,
        user="root",
        password="YOUR_MYSQL_PASSWORD",
        database="Laundry"
    )
    return conn
if __name__ == "__main__" :
    try :
        conn = get_connection()
        print("เชื่อมต่อฐานข้อมูลสำเร็จ!")
        cursor = conn.cursor()
        cursor.execute("SHOW TABLES ;")
        print("ตารางที่มีอยู่ในฐานข้อมูล :")
        for table in cursor.fetchall() :
            print(" -",table[0])
        conn.close()
    except mysql.connector.Error as err:
        print("เชื่อมต่อไม่สำเร็จ:",err)        